"""
db.py - the ONLY module that talks to Relate (the `relate-db` Python SDK).

Everything SDK-specific is isolated here:
  * connection handling (single writer, many read-only readers),
  * schema bootstrap (constraints + indexes),
  * every Cypher statement used by BrowserGraph, as named module-level constants.

If the Relate API changes, this is the only file that should need edits.

Graph model
-----------
History layer (written only by `sync`):
  (:Page {url, title, domain, last_visit})
  (:File {uid, filename, path, mime_type, downloaded_at, source_url})
  (:Search {term, last_used})
  (:Page)-[:NAVIGATED_TO {visit_id, timestamp, transition}]->(:Page)
  (:Page)-[:DOWNLOADED   {timestamp}]->(:File)
  (:Search)-[:RESULTED_IN]->(:Page)              # the search-results page of that term
  (:SyncState {source, last_visit_id})            # bookkeeping for incremental sync

Agent memory layer (written only by the annotation tools; never touches the history layer):
  (:Note {id, text, created_at})-[:ABOUT]->(:Page|:File)
  (:Page|:File)-[:TAGGED]->(:Tag {name})
  (:Project {name, description, created_at})-[:INCLUDES {added_at}]->(:Page|:File)

All timestamps are stored as integer Unix epoch seconds (UTC) so that Cypher can
do cheap arithmetic on them; they are converted to ISO-8601 only on the way out.

Why edges carry a "session" predicate
-------------------------------------
Browsers record one NAVIGATED_TO edge per visit, so a popular link can exist
hundreds of times over months. A raw variable-length path would therefore stitch
together unrelated days. All multi-hop queries below only follow a chain when each
hop happens at-or-after the previous one and within SESSION_GAP_SECONDS of it,
which is what makes the answer "how did I get here *that time*".
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

import relate  # pip install relate-db  (import name: relate)

import loops
import topics

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

#: Max time between two consecutive hops for them to count as the same session.
SESSION_GAP_SECONDS = 30 * 60
#: A download may be recorded a few seconds "before" the last visit timestamp.
DOWNLOAD_SLACK_SECONDS = 10
#: Maximum number of hops followed backwards/forwards.
MAX_HOPS = 3
#: Rows per UNWIND statement (Relate docs recommend a few tens of thousands max).
BATCH_SIZE = 5_000
#: A single-file .rl store is either held by ONE writer or by any number of readers, never
#: both. Opens retry with backoff for this long before giving up (accesses last ms-seconds).
LOCK_WAIT_SECONDS = 15.0


def resolve_db_path(path: str | os.PathLike | None = None) -> Path:
    """Explicit argument > $BROWSERGRAPH_DB > ~/.browsergraph/browsergraph.rl"""
    if path:
        return Path(path).expanduser()
    env = os.environ.get("BROWSERGRAPH_DB")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".browsergraph" / "browsergraph.rl"


class GraphNotFoundError(RuntimeError):
    """The .rl file does not exist yet (the user has not run `sync`)."""


class GraphLockedError(RuntimeError):
    """The store stayed locked for LOCK_WAIT_SECONDS (a sync is running, or readers are busy)."""


# --------------------------------------------------------------------------- #
# Cypher: schema
# --------------------------------------------------------------------------- #

SCHEMA_STATEMENTS: tuple[str, ...] = (
    "CREATE CONSTRAINT page_url IF NOT EXISTS FOR (p:Page) REQUIRE p.url IS UNIQUE",
    "CREATE CONSTRAINT file_uid IF NOT EXISTS FOR (f:File) REQUIRE f.uid IS UNIQUE",
    "CREATE CONSTRAINT sync_source IF NOT EXISTS FOR (s:SyncState) REQUIRE s.source IS UNIQUE",
    "CREATE CONSTRAINT search_term IF NOT EXISTS FOR (s:Search) REQUIRE s.term IS UNIQUE",
    "CREATE CONSTRAINT note_id IF NOT EXISTS FOR (n:Note) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT tag_name IF NOT EXISTS FOR (t:Tag) REQUIRE t.name IS UNIQUE",
    "CREATE CONSTRAINT project_name IF NOT EXISTS FOR (p:Project) REQUIRE p.name IS UNIQUE",
    "CREATE CONSTRAINT tab_url IF NOT EXISTS FOR (t:Tab) REQUIRE t.url IS UNIQUE",
    "CREATE CONSTRAINT reminder_id IF NOT EXISTS FOR (r:Reminder) REQUIRE r.id IS UNIQUE",
    "CREATE CONSTRAINT meta_key IF NOT EXISTS FOR (m:Meta) REQUIRE m.key IS UNIQUE",
    "CREATE INDEX page_domain IF NOT EXISTS FOR (p:Page) ON (p.domain)",
)

# --------------------------------------------------------------------------- #
# Cypher: writes (all idempotent -> re-running `sync` never duplicates anything)
# --------------------------------------------------------------------------- #

UPSERT_PAGES = """
UNWIND $rows AS r
MERGE (p:Page {url: r.url})
SET p.domain = r.domain,
    p.title = CASE WHEN r.title <> '' THEN r.title ELSE coalesce(p.title, '') END,
    p.last_visit = CASE WHEN p.last_visit IS NULL OR r.last_visit > p.last_visit
                        THEN r.last_visit ELSE p.last_visit END
"""

# visit_id (e.g. "chrome:Default:1234") is the natural key of a navigation: it makes
# the MERGE idempotent while still keeping one edge per real visit.
UPSERT_NAVIGATIONS = """
UNWIND $rows AS r
MATCH (a:Page {url: r.src}), (b:Page {url: r.dst})
MERGE (a)-[e:NAVIGATED_TO {visit_id: r.visit_id}]->(b)
SET e.timestamp = r.timestamp, e.transition = r.transition
"""

UPSERT_FILES = """
UNWIND $rows AS r
MERGE (f:File {uid: r.uid})
SET f.filename = r.filename, f.path = r.path, f.mime_type = r.mime_type,
    f.downloaded_at = r.downloaded_at, f.source_url = r.source_url
"""

UPSERT_DOWNLOADS = """
UNWIND $rows AS r
MATCH (p:Page {url: r.page_url}), (f:File {uid: r.uid})
MERGE (p)-[d:DOWNLOADED]->(f)
SET d.timestamp = r.timestamp
"""

# A search term links to the results page it produced (one term can have many result pages).
UPSERT_SEARCHES = """
UNWIND $rows AS r
MATCH (p:Page {url: r.url})
MERGE (s:Search {term: r.term})
SET s.last_used = CASE WHEN s.last_used IS NULL OR r.ts > s.last_used THEN r.ts ELSE s.last_used END
MERGE (s)-[:RESULTED_IN]->(p)
"""

GET_SYNC_STATE = "MATCH (s:SyncState {source: $source}) RETURN s.last_visit_id AS last_visit_id"

SET_SYNC_STATE = """
MERGE (s:SyncState {source: $source})
SET s.last_visit_id = $last_visit_id, s.synced_at = $synced_at
"""

# --------------------------------------------------------------------------- #
# Cypher: reads
# --------------------------------------------------------------------------- #

# "A chain of relationships `rs` is one browsing session": every hop is at-or-after
# the previous one and no more than $gap seconds later. (When rs has a single
# element, range(0, -1) is empty and the predicate is trivially true.)
_SESSION = """ALL(i IN range(0, size(rs) - 2)
          WHERE rs[i].timestamp <= rs[i + 1].timestamp
            AND rs[i + 1].timestamp - rs[i].timestamp <= $gap)"""

# Tool 1 - where did this file come from?
#   (a)-[:NAVIGATED_TO*1..3]->(src)-[:DOWNLOADED]->(f)
# Both OPTIONAL MATCHes are deliberate: a file whose source page is unknown, or whose source
# page has no recorded predecessor (typed URL, bookmark), still comes back - with no trail.
FIND_FILE_ORIGIN = f"""
MATCH (f:File)
WHERE toLower(f.filename) CONTAINS $needle OR toLower(f.path) CONTAINS $needle
WITH f ORDER BY f.downloaded_at DESC LIMIT $file_limit
OPTIONAL MATCH (src:Page)-[dl:DOWNLOADED]->(f)
OPTIONAL MATCH path = (a:Page)-[rs:NAVIGATED_TO*1..{MAX_HOPS}]->(src)
WHERE {_SESSION}
  AND last(rs).timestamp <= dl.timestamp + $slack
  AND dl.timestamp - last(rs).timestamp <= $gap
WITH f, src,
     [n IN nodes(path) | n.url]   AS urls,
     [n IN nodes(path) | n.title] AS titles,
     last(rs).timestamp           AS ts
RETURN f.uid AS uid, f.filename AS filename, f.path AS path,
       f.mime_type AS mime_type, f.downloaded_at AS downloaded_at,
       f.source_url AS source_url,
       src.url AS page_url, src.title AS page_title, src.domain AS page_domain,
       urls, titles, max(ts) AS ts
ORDER BY downloaded_at DESC, size(urls) DESC, ts DESC
"""

# Tool 1 fallback - find files whose connected download page or same-session trail matches $needle.
FIND_FILE_BY_CONTEXT = f"""
MATCH (src:Page)-[dl:DOWNLOADED]->(f:File)
OPTIONAL MATCH path = (a:Page)-[rs:NAVIGATED_TO*1..{MAX_HOPS}]->(src)
WHERE {_SESSION}
  AND last(rs).timestamp <= dl.timestamp + $slack
  AND dl.timestamp - last(rs).timestamp <= $gap
WITH f, src, path, rs
WHERE toLower(src.title) CONTAINS $needle OR toLower(src.url) CONTAINS $needle
   OR (path IS NOT NULL AND ANY(n IN nodes(path) WHERE toLower(n.title) CONTAINS $needle OR toLower(n.url) CONTAINS $needle))
WITH f, src,
     [n IN nodes(path) | n.url]   AS urls,
     [n IN nodes(path) | n.title] AS titles,
     last(rs).timestamp           AS ts
RETURN f.uid AS uid, f.filename AS filename, f.path AS path,
       f.mime_type AS mime_type, f.downloaded_at AS downloaded_at,
       f.source_url AS source_url,
       src.url AS page_url, src.title AS page_title, src.domain AS page_domain,
       urls, titles, max(ts) AS ts
ORDER BY downloaded_at DESC, size(urls) DESC, ts DESC
"""

EXPORT_NAVIGATIONS = """
MATCH (a:Page)-[e:NAVIGATED_TO]->(b:Page)
RETURN a.url AS src, a.title AS src_title, a.domain AS src_domain, a.last_visit AS src_last_visit,
       b.url AS dst, b.title AS dst_title, b.domain AS dst_domain, b.last_visit AS dst_last_visit,
       e.timestamp AS timestamp, e.transition AS transition
ORDER BY e.timestamp DESC
LIMIT $limit
"""

EXPORT_DOWNLOADS = """
MATCH (p:Page)-[d:DOWNLOADED]->(f:File)
RETURN p.url AS src, p.title AS src_title, p.domain AS src_domain, p.last_visit AS src_last_visit,
       f.uid AS dst, f.filename AS filename, f.path AS path, f.mime_type AS mime_type,
       f.downloaded_at AS downloaded_at, f.source_url AS source_url,
       d.timestamp AS timestamp
ORDER BY d.timestamp DESC
LIMIT $limit
"""

# Tool 2 - seeds: pages whose title or URL contain ALL the given words.
FIND_SEED_PAGES = """
MATCH (p:Page)
WHERE ALL(w IN $words WHERE toLower(p.title) CONTAINS w OR toLower(p.url) CONTAINS w)
RETURN p.url AS url, p.title AS title, p.domain AS domain, p.last_visit AS last_visit
ORDER BY last_visit DESC
LIMIT $limit
"""

# Tool 2 - what led to the page (<= MAX_HOPS hops back, same session)
TRAILS_BEFORE_PAGE = f"""
MATCH (p:Page {{url: $url}})
MATCH path = (p)<-[back:NAVIGATED_TO*1..{MAX_HOPS}]-(a:Page)
WITH path, reverse(back) AS rs
WHERE {_SESSION}
WITH [n IN reverse(nodes(path)) | n.url]   AS urls,
     [n IN reverse(nodes(path)) | n.title] AS titles,
     last(rs).timestamp                    AS ts
RETURN urls, titles, max(ts) AS ts
ORDER BY size(urls) DESC, ts DESC
LIMIT $limit
"""
# (Anchored at the known page and walked backwards: the planner otherwise expands from every Page,
#  ~300 ms on a 40k-page history instead of ~1 ms.)

# Tool 2 - where the user went next (<= MAX_HOPS hops forward, same session)
TRAILS_AFTER_PAGE = f"""
MATCH path = (p:Page {{url: $url}})-[rs:NAVIGATED_TO*1..{MAX_HOPS}]->(b:Page)
WHERE {_SESSION}
WITH [n IN nodes(path) | n.url]   AS urls,
     [n IN nodes(path) | n.title] AS titles,
     last(rs).timestamp           AS ts
RETURN urls, titles, max(ts) AS ts
ORDER BY size(urls) DESC, ts DESC
LIMIT $limit
"""

FILES_FROM_PAGE = """
MATCH (:Page {url: $url})-[dl:DOWNLOADED]->(f:File)
RETURN f.filename AS filename, f.mime_type AS mime_type, f.downloaded_at AS downloaded_at, f.path AS path
ORDER BY dl.timestamp DESC
LIMIT $limit
"""

# Tool 3 - "bridge" domains. Three signals, merged in Python (see top_connected_domains):
#   direct   : downloads that start on a page of the domain
DOMAIN_DIRECT_DOWNLOADS = """
MATCH (p:Page)-[:DOWNLOADED]->(f:File)
WHERE p.domain <> ''
RETURN p.domain AS domain, count(DISTINCT f) AS direct_downloads
"""

#   gateway  : the domain sent the user (cross-domain, same session) to a page that downloaded
DOMAIN_GATEWAY_DOWNLOADS = """
MATCH (a:Page)-[e:NAVIGATED_TO]->(b:Page)-[dl:DOWNLOADED]->(f:File)
WHERE a.domain <> '' AND a.domain <> b.domain
  AND e.timestamp <= dl.timestamp + $slack
  AND dl.timestamp - e.timestamp <= $gap
RETURN a.domain AS domain, count(DISTINCT f) AS gateway_downloads
"""

#   bridge   : the domain sits in the MIDDLE of cross-domain chains (a -> THIS -> c), i.e. it
#              keeps a long research session going across sites.
DOMAIN_BRIDGE_PATHS = """
MATCH (a:Page)-[e1:NAVIGATED_TO]->(b:Page)-[e2:NAVIGATED_TO]->(c:Page)
WHERE b.domain <> '' AND a.domain <> b.domain AND b.domain <> c.domain
  AND e1.timestamp <= e2.timestamp
  AND e2.timestamp - e1.timestamp <= $gap
RETURN b.domain AS domain, count(*) AS bridge_paths
"""

STATS = (
    ("pages", "MATCH (p:Page) RETURN count(p) AS n"),
    ("files", "MATCH (f:File) RETURN count(f) AS n"),
    ("navigations", "MATCH ()-[e:NAVIGATED_TO]->() RETURN count(e) AS n"),
    ("downloads", "MATCH ()-[d:DOWNLOADED]->() RETURN count(d) AS n"),
    ("searches", "MATCH (s:Search) RETURN count(s) AS n"),
    ("notes", "MATCH (n:Note) RETURN count(n) AS n"),
    ("projects", "MATCH (p:Project) RETURN count(p) AS n"),
    ("tabs", "MATCH (t:Tab) RETURN count(t) AS n"),
    ("reminders", "MATCH (r:Reminder) RETURN count(r) AS n"),
)

#: weight of "this domain leads to a download" vs. "this domain is a mid-session stop"
DOWNLOAD_WEIGHT = 5

# --------------------------------------------------------------------------- #
# Cypher: search context, timeline, connections
# --------------------------------------------------------------------------- #

# Which of these pages are search-results pages, and for what?
SEARCHES_FOR_URLS = """
MATCH (s:Search)-[:RESULTED_IN]->(p:Page)
WHERE p.url IN $urls
RETURN p.url AS url, collect(DISTINCT s.term) AS terms
"""

# Searches matching a keyword, and the results page they produced.
RECENT_PAGES = """
MATCH (p:Page) WHERE p.last_visit >= $since
RETURN p.url AS url, p.title AS title, p.domain AS domain, p.last_visit AS last_visit
ORDER BY last_visit DESC
LIMIT $limit
"""
ALL_TAB_URLS = "MATCH (t:Tab) RETURN t.url AS url"
ALL_REMINDER_TARGETS = "MATCH (r:Reminder)-[:ABOUT]->(x) RETURN DISTINCT coalesce(x.url, x.path) AS location"

FIND_SEARCHES = """
MATCH (s:Search)-[:RESULTED_IN]->(p:Page)
WHERE ALL(w IN $words WHERE s.term CONTAINS w)
RETURN s.term AS term, s.last_used AS last_used, p.url AS url, p.title AS title, p.last_visit AS last_visit
ORDER BY last_used DESC, last_visit DESC
LIMIT $limit
"""

TIMELINE_NAVIGATIONS = """
MATCH (a:Page)-[e:NAVIGATED_TO]->(b:Page)
WHERE e.timestamp >= $start AND e.timestamp < $end
RETURN a.url AS src, a.title AS src_title, a.domain AS src_domain,
       b.url AS dst, b.title AS dst_title, b.domain AS dst_domain,
       e.timestamp AS ts
ORDER BY ts
LIMIT $max_rows
"""

TIMELINE_DOWNLOADS = """
MATCH (p:Page)-[d:DOWNLOADED]->(f:File)
WHERE d.timestamp >= $start AND d.timestamp < $end
RETURN p.url AS page_url, p.title AS page_title, p.domain AS domain,
       f.filename AS filename, f.path AS path, d.timestamp AS ts
ORDER BY ts
"""

# Endpoint resolution for find_connection / annotate. `exact` ranks precise hits first.
RESOLVE_PAGES = """
MATCH (p:Page)
WHERE p.url = $raw OR toLower(p.title) CONTAINS $needle OR toLower(p.url) CONTAINS $needle
RETURN 'Page' AS kind, p.url AS key, p.title AS title, p.url AS location, p.last_visit AS ts,
       (p.url = $raw OR toLower(p.title) = $needle) AS exact
ORDER BY exact DESC, ts DESC
LIMIT $limit
"""
RESOLVE_FILES = """
MATCH (f:File)
WHERE f.uid = $raw OR toLower(f.filename) CONTAINS $needle OR toLower(f.path) CONTAINS $needle
RETURN 'File' AS kind, f.uid AS key, f.filename AS title, f.path AS location, f.downloaded_at AS ts,
       (f.uid = $raw OR toLower(f.filename) = $needle OR f.path = $raw) AS exact
ORDER BY exact DESC, ts DESC
LIMIT $limit
"""
RESOLVE_SEARCHES = """
MATCH (s:Search)
WHERE s.term CONTAINS $needle
RETURN 'Search' AS kind, s.term AS key, s.term AS title, '' AS location, s.last_used AS ts,
       (s.term = $needle) AS exact
ORDER BY exact DESC, ts DESC
LIMIT $limit
"""

#: label -> unique key property. Labels/keys are interpolated into Cypher ONLY from this whitelist.
_KEY = {"Page": "url", "File": "uid", "Search": "term"}
_CONNECTION_RELS = "NAVIGATED_TO|DOWNLOADED|RESULTED_IN"


def _shortest_path_query(kind_a: str, kind_b: str, max_hops: int) -> str:
    return f"""
MATCH (a:{kind_a} {{{_KEY[kind_a]}: $a}}), (b:{kind_b} {{{_KEY[kind_b]}: $b}})
MATCH p = shortestPath((a)-[:{_CONNECTION_RELS}*..{int(max_hops)}]-(b))
RETURN [n IN nodes(p) | {{kind: labels(n)[0], key: coalesce(n.url, n.uid, n.term),
                          title: coalesce(n.title, n.filename, n.term), domain: n.domain}}] AS nodes,
       [r IN relationships(p) | {{type: type(r), ts: r.timestamp,
                                  src: coalesce(startNode(r).url, startNode(r).uid, startNode(r).term)}}] AS rels
"""

#: Pending items that the graph links within a few hops, never THROUGH a "hub" (a homepage or an inbox
#: touching hundreds of pages proves nothing). Each item expands its neighbourhood one hop at a time,
#: refusing to expand hubs; two items share a thread when their neighbourhoods meet. Bounded by the
#: hub degree, so it stays fast on real histories where shortestPath would wander through google.com.
THREAD_HUB_DEGREE = 30
_THREAD_RELS = "NAVIGATED_TO|DOWNLOADED|RESULTED_IN|INCLUDES"
LOOP_START_NODES = """
UNWIND $urls AS u MATCH (p:Page {url: u}) RETURN u AS url, id(p) AS id
"""
LOOP_NEIGHBOURS = f"""
UNWIND $ids AS x
MATCH (n) WHERE id(n) = x
MATCH (n)-[:{_THREAD_RELS}]-(m)
WITH x, m, COUNT {{ (m)--() }} AS deg
WHERE deg <= $hub
RETURN DISTINCT x, id(m) AS id, labels(m)[0] AS kind,
       coalesce(m.url, m.uid, m.term, m.name) AS key, coalesce(m.title, m.filename, m.term, m.name) AS title
"""


# --------------------------------------------------------------------------- #
# Cypher: agent memory layer (Note / Tag / Project). Only these labels are ever written by tools.
# --------------------------------------------------------------------------- #

def _annotate_note_query(kind: str) -> str:
    return (f"MATCH (x:{kind} {{{_KEY[kind]}: $key}}) "
            "CREATE (n:Note {id: $id, text: $text, created_at: $now})-[:ABOUT]->(x) RETURN n.id AS id")


def _annotate_tags_query(kind: str) -> str:
    return (f"MATCH (x:{kind} {{{_KEY[kind]}: $key}}) UNWIND $tags AS t "
            "MERGE (tg:Tag {name: t}) MERGE (x)-[:TAGGED]->(tg) RETURN count(*) AS n")


def _annotate_project_query(kind: str) -> str:
    return (f"MATCH (x:{kind} {{{_KEY[kind]}: $key}}) "
            "MERGE (p:Project {name: $project}) ON CREATE SET p.created_at = $now "
            "SET p.description = CASE WHEN $description <> '' THEN $description ELSE p.description END "
            "MERGE (p)-[r:INCLUDES]->(x) ON CREATE SET r.added_at = $now RETURN p.name AS project")


RECALL_NOTES = """
MATCH (n:Note)-[:ABOUT]->(x)
RETURN labels(x)[0] AS kind, coalesce(x.url, x.uid) AS key, coalesce(x.filename, x.title) AS title,
       coalesce(x.url, x.path) AS location, n.id AS id, n.text AS text, n.created_at AS created_at
"""
RECALL_TAGS = """
MATCH (x)-[:TAGGED]->(t:Tag)
RETURN labels(x)[0] AS kind, coalesce(x.url, x.uid) AS key, coalesce(x.filename, x.title) AS title,
       coalesce(x.url, x.path) AS location, t.name AS tag
"""
RECALL_PROJECTS = """
MATCH (p:Project)-[r:INCLUDES]->(x)
RETURN labels(x)[0] AS kind, coalesce(x.url, x.uid) AS key, coalesce(x.filename, x.title) AS title,
       coalesce(x.url, x.path) AS location, p.name AS project, p.description AS description,
       r.added_at AS added_at
"""
# Pages/files one hop away from a project's items that are NOT in the project yet: what the
# graph suggests the agent may have missed.
PROJECT_NEIGHBORS = """
MATCH (pr:Project {name: $project})-[:INCLUDES]->(x)
MATCH (x)-[:NAVIGATED_TO|DOWNLOADED]-(y)
WHERE (y:Page OR y:File) AND NOT (pr)-[:INCLUDES]->(y)
RETURN labels(y)[0] AS kind, coalesce(y.url, y.uid) AS key, coalesce(y.filename, y.title) AS title,
       coalesce(y.url, y.path) AS location, count(DISTINCT x) AS links
ORDER BY links DESC
LIMIT $limit
"""

ANNOTATIONS_FOR_PAGES = """
MATCH (x:Page) WHERE x.url IN $keys
OPTIONAL MATCH (n:Note)-[:ABOUT]->(x)
OPTIONAL MATCH (x)-[:TAGGED]->(t:Tag)
OPTIONAL MATCH (p:Project)-[:INCLUDES]->(x)
RETURN x.url AS key, collect(DISTINCT n.text) AS notes, collect(DISTINCT t.name) AS tags,
       collect(DISTINCT p.name) AS projects
"""
ANNOTATIONS_FOR_FILES = ANNOTATIONS_FOR_PAGES.replace("x:Page) WHERE x.url", "x:File) WHERE x.uid").replace(
    "RETURN x.url AS key", "RETURN x.uid AS key")

FORGET_NOTE = "MATCH (n:Note {id: $id}) DETACH DELETE n RETURN count(*) AS n"
FORGET_TAG = "MATCH (t:Tag {name: $tag}) DETACH DELETE t RETURN count(*) AS n"
FORGET_PROJECT = "MATCH (p:Project {name: $project}) DETACH DELETE p RETURN count(*) AS n"


def _untag_query(kind: str) -> str:
    return f"MATCH (x:{kind} {{{_KEY[kind]}: $key}})-[r:TAGGED]->(:Tag {{name: $tag}}) DELETE r RETURN count(*) AS n"


def _unproject_query(kind: str) -> str:
    return (f"MATCH (:Project {{name: $project}})-[r:INCLUDES]->(x:{kind} {{{_KEY[kind]}: $key}}) "
            "DELETE r RETURN count(*) AS n")


# --------------------------------------------------------------------------- #
# Cypher: open tabs ("open loops") and reminders. Written by the browser extension (via
# `cli.py serve`) and by the remind_me / resolve_loop tools. Never touches the history layer
# except to MERGE a Page for a tab whose URL was not synced yet.
# --------------------------------------------------------------------------- #

UPSERT_TABS = """
UNWIND $rows AS r
MERGE (p:Page {url: r.url})
ON CREATE SET p.domain = r.domain, p.title = r.title, p.last_visit = r.last_access
MERGE (t:Tab {url: r.url})
ON CREATE SET t.first_seen = $now, t.status = 'open'
SET t.title = r.title, t.domain = r.domain, t.kind = r.kind, t.pinned = r.pinned, t.last_seen = $now,
    t.last_access = CASE WHEN r.last_access > coalesce(t.last_access, 0) THEN r.last_access ELSE t.last_access END
WITH t, p, r
SET t.status = CASE
        WHEN t.status = 'done' AND r.last_access <= coalesce(t.done_at, 0) THEN 'done'
        WHEN t.status = 'archived' AND r.last_access <= coalesce(t.archived_at, 0) THEN 'archived'
        WHEN r.close THEN 'parked' ELSE 'open' END,
    t.parked_at = CASE WHEN r.close THEN $now ELSE t.parked_at END
MERGE (t)-[:SHOWS]->(p)
RETURN t.url AS url
"""
# Tabs that were open in the previous snapshot but not in this one: the user closed them by hand.
MARK_TABS_GONE = """
MATCH (t:Tab {status: 'open'}) WHERE NOT t.url IN $urls
SET t.status = 'gone', t.gone_at = $now
RETURN count(t) AS n
"""
LIST_TABS = """
MATCH (t:Tab) WHERE t.status IN $statuses
RETURN t.url AS url, t.title AS title, t.domain AS domain, t.kind AS kind, t.status AS status,
       t.pinned AS pinned, t.first_seen AS first_seen, t.last_access AS last_access, t.parked_at AS parked_at,
       t.snooze_until AS snooze_until, t.last_nudged AS last_nudged, t.done_at AS done_at
"""
TAB_DONE = "MATCH (t:Tab {url: $url}) SET t.status = 'done', t.done_at = $now RETURN t.url AS url"
TAB_SNOOZE = "MATCH (t:Tab {url: $url}) SET t.snooze_until = $until RETURN t.url AS url"
TABS_NUDGED = "UNWIND $urls AS u MATCH (t:Tab {url: u}) SET t.last_nudged = $now"
TABS_NUDGED_SINCE = "MATCH (t:Tab) WHERE t.last_nudged >= $since RETURN count(t) AS n"
ARCHIVE_TABS = "UNWIND $urls AS u MATCH (t:Tab {url: u}) SET t.status = 'archived', t.archived_at = $now"
GET_META = "MATCH (m:Meta {key: $key}) RETURN m.value AS value"
SET_META = "MERGE (m:Meta {key: $key}) SET m.value = $value"


def _create_reminder_query(kind: str) -> str:
    return (f"MATCH (x:{kind} {{{_KEY[kind]}: $key}}) "
            "CREATE (r:Reminder {id: $id, text: $text, due_at: $due, created_at: $now, status: 'pending'})"
            "-[:ABOUT]->(x) RETURN r.id AS id")


LIST_REMINDERS = """
MATCH (r:Reminder) WHERE r.status IN $statuses
OPTIONAL MATCH (r)-[:ABOUT]->(x)
RETURN r.id AS id, r.text AS text, r.due_at AS due_at, r.status AS status, r.created_at AS created_at,
       labels(x)[0] AS kind, coalesce(x.url, x.uid) AS key, coalesce(x.filename, x.title) AS title,
       coalesce(x.url, x.path) AS location
ORDER BY due_at
"""
REMINDER_DONE = "MATCH (r:Reminder {id: $id}) SET r.status = 'done', r.done_at = $now RETURN r.id AS id"
REMINDER_SNOOZE = "MATCH (r:Reminder {id: $id}) SET r.due_at = $until, r.status = 'pending' RETURN r.id AS id"
REMINDERS_NUDGED = "UNWIND $ids AS i MATCH (r:Reminder {id: i}) SET r.status = 'sent', r.sent_at = $now"

# --------------------------------------------------------------------------- #
# Read-only Cypher for agents
# --------------------------------------------------------------------------- #

#: Defense in depth only: the real guarantee is that agent queries run on a read_only connection,
#: which Relate itself refuses to write through (WriteOnReadOnlyAccessDatabase).
_WRITE_CLAUSE = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD|FOREACH)\b", re.IGNORECASE)
_STRING_OR_COMMENT = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`|//[^\n]*|/\*.*?\*/", re.DOTALL)
MAX_CYPHER_ROWS = 500

SCHEMA_EXAMPLES = (
    ("Pages I reached from a search for 'graph'",
     "MATCH (s:Search)-[:RESULTED_IN]->(r:Page)-[:NAVIGATED_TO]->(p:Page) "
     "WHERE s.term CONTAINS 'graph' RETURN s.term, p.title, p.url LIMIT 20"),
    ("Files downloaded from a domain",
     "MATCH (p:Page {domain: 'github.com'})-[:DOWNLOADED]->(f:File) RETURN f.filename, p.url, f.downloaded_at"),
    ("Two-hop trails ending in a PDF download, same session (timestamps are Unix seconds)",
     "MATCH (a:Page)-[e1:NAVIGATED_TO]->(b:Page)-[d:DOWNLOADED]->(f:File) "
     "WHERE f.mime_type = 'application/pdf' AND d.timestamp - e1.timestamp <= 1800 "
     "RETURN a.title, b.title, f.filename"),
    ("Everything the agent saved to a project",
     "MATCH (p:Project {name: 'thesis'})-[:INCLUDES]->(x) OPTIONAL MATCH (n:Note)-[:ABOUT]->(x) "
     "RETURN labels(x)[0], coalesce(x.title, x.filename), collect(n.text)"),
)


# --------------------------------------------------------------------------- #
# Small helpers (no SDK involved)
# --------------------------------------------------------------------------- #

def iso(ts: int | float | None) -> str | None:
    """Unix seconds -> local ISO-8601 string (what an LLM / human wants to read)."""
    if ts is None:
        return None
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


_RELATIVE = re.compile(r"^\s*(\d+)\s*(m|min|h|d|w)\s*(ago)?\s*$", re.IGNORECASE)


def parse_when(value: str | None, *, now: float | None = None) -> int | None:
    """
    Agent-friendly time parsing -> Unix seconds.
    Accepts ISO-8601 ('2026-12-07', '2026-12-07T14:00', '...Z', '...-05:00'; naive = local time),
    'now', 'today', 'yesterday', or a relative amount like '24h', '7d', '2w', '90m'.
    """
    if value is None or not str(value).strip():
        return None
    v = str(value).strip().lower()
    now = time.time() if now is None else now
    if v == "now":
        return int(now)
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    if v == "today":
        return int(midnight.timestamp())
    if v == "yesterday":
        return int((midnight - timedelta(days=1)).timestamp())
    m = _RELATIVE.match(v)
    if m:
        unit = {"m": 60, "min": 60, "h": 3600, "d": 86_400, "w": 604_800}[m.group(2)]
        return int(now - int(m.group(1)) * unit)
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"Cannot read time {value!r}. Use ISO-8601 (2026-12-07 or 2026-12-07T14:00), "
            "'today', 'yesterday', or a relative amount like '24h' / '7d'."
        ) from exc
    if dt.tzinfo is None:
        dt = dt.astimezone()   # naive -> local time
    return int(dt.timestamp())


_WEEKDAYS = {d: i for i, names in enumerate((
    ("lunes", "monday", "mon"), ("martes", "tuesday", "tue"), ("miércoles", "miercoles", "wednesday", "wed"),
    ("jueves", "thursday", "thu"), ("viernes", "friday", "fri"), ("sábado", "sabado", "saturday", "sat"),
    ("domingo", "sunday", "sun"))) for d in names}
_IN = re.compile(r"^\s*(?:in|en|\+)?\s*(\d+)\s*(m|min|h|d|w)\s*$", re.IGNORECASE)


def parse_due(value: str | None, *, now: float | None = None) -> int:
    """
    When a reminder should fire -> Unix seconds (future).
    Accepts ISO-8601, 'tomorrow'/'mañana' (9:00), 'tonight'/'esta noche' (20:00),
    'next week'/'próxima semana' (+7 days, 9:00), or a relative amount: 'in 2h', 'en 3d', '+30m', '1w'.
    """
    now = time.time() if now is None else now
    v = " ".join(str(value or "").strip().lower().split())
    if not v:
        raise ValueError("Say when: e.g. 'tomorrow', 'in 2h', '2026-12-10T09:00'.")
    base = datetime.fromtimestamp(now)
    nine = base.replace(hour=9, minute=0, second=0, microsecond=0)
    day = re.sub(r"^(el próximo|el proximo|para el|el|on|this|este|next|for)\s+", "", v)
    if day in _WEEKDAYS:                                 # 'el viernes' / 'friday' -> next one, 9:00
        ahead = (_WEEKDAYS[day] - base.weekday()) % 7 or 7
        return int((nine + timedelta(days=ahead)).timestamp())
    if re.match(r"^(in|en|\+)?\s*\d", v):                 # 'en 3 días' -> 'en 3d'
        v = re.sub(r"\s*(minutos?|minutes?|mins?)$", "m", v)
        v = re.sub(r"\s*(horas?|hours?|hrs?)$", "h", v)
        v = re.sub(r"\s*(días|dias|día|dia|days?)$", "d", v)
        v = re.sub(r"\s*(semanas?|weeks?)$", "w", v)
    if v in ("tomorrow", "mañana", "manana"):
        return int((nine + timedelta(days=1)).timestamp())
    if v in ("tonight", "esta noche", "hoy en la noche"):
        t = base.replace(hour=20, minute=0, second=0, microsecond=0)
        return int(t.timestamp() if t.timestamp() > now else now + 3600)
    if v in ("next week", "próxima semana", "proxima semana", "la otra semana"):
        return int((nine + timedelta(days=7)).timestamp())
    m = _IN.match(v)
    if m:
        unit = {"m": 60, "min": 60, "h": 3600, "d": 86_400, "w": 604_800}[m.group(2)]
        return int(now + int(m.group(1)) * unit)
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Cannot read due time {value!r}. Use 'tomorrow', 'in 2h', 'en 3d', "
                         "'next week' or ISO-8601 like 2026-12-10T09:00.") from exc
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return int(dt.timestamp())


def check_read_only_cypher(query: str) -> str | None:
    """Return an error message if `query` contains a write clause (outside strings/comments)."""
    stripped = _STRING_OR_COMMENT.sub(" ", query)
    m = _WRITE_CLAUSE.search(stripped)
    if m:
        return (f"Only read queries are allowed here (found {m.group(1).upper()}). "
                "Use annotate / forget_annotation to save things.")
    return None


def _json_safe(value: Any) -> Any:
    """Relate values (temporal, point, vector...) -> JSON-friendly."""
    try:
        json.dumps(value)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {k: _json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_json_safe(v) for v in value]
        return str(value)


def _clip(text: str | None, n: int = 90) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _batched(rows: Iterable[dict], size: int = BATCH_SIZE) -> Iterator[list[dict]]:
    batch: list[dict] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def _trail(urls: Sequence[str], titles: Sequence[str | None], ts: int | None) -> dict:
    return {
        "hops": len(urls) - 1,
        "last_hop_at": iso(ts),
        "pages": [{"title": _clip(t) or u, "url": u} for u, t in zip(urls, titles)],
    }


def _drop_subtrails(trails: list[dict], *, anchored_at_end: bool) -> list[dict]:
    """
    A 3-hop chain a->b->c->p also yields b->c->p and c->p. Those add no information,
    so keep only chains that are not a suffix (anchored_at_end) / prefix of a longer one.
    Input must be sorted longest-first.
    """
    kept: list[dict] = []
    for t in trails:
        urls = [p["url"] for p in t["pages"]]
        redundant = False
        for k in kept:
            ku = [p["url"] for p in k["pages"]]
            if len(ku) > len(urls) and (
                ku[-len(urls):] == urls if anchored_at_end else ku[: len(urls)] == urls
            ):
                redundant = True
                break
        if not redundant:
            kept.append(t)
    return kept


def _breadcrumb(trail: dict, *, mark: int | None = None, tail: str = "") -> str:
    parts = [p["title"] for p in trail["pages"]]
    if mark is not None:
        parts[mark] = f"«{parts[mark]}»"
    return " → ".join(parts) + tail


# --------------------------------------------------------------------------- #
# The Relate wrapper
# --------------------------------------------------------------------------- #

_SEARCH_SUFFIX = re.compile(r"\s+[-–]\s+(Google Search|Buscar con Google|Búsqueda de Google|Bing|DuckDuckGo)$", re.I)


def _via_label(n: dict) -> str:
    """Readable name for a node a thread passes through: searches show as 🔍 term, files as 📄 name."""
    title = n.get("title") or n.get("key") or ""
    if n.get("kind") == "Search" or _SEARCH_SUFFIX.search(title):
        return "🔍 " + _clip(_SEARCH_SUFFIX.sub("", title), 45)
    if n.get("kind") == "File":
        return "📄 " + _clip(title, 45)
    return _clip(title, 50)


def _secs(v: Any) -> int:
    """Browser timestamps come in ms (tab.lastAccessed); store seconds."""
    try:
        x = float(v or 0)
    except (TypeError, ValueError):
        return 0
    x = x / 1000 if x > 1e11 else x
    return int(x) if x > 1e9 else 0        # anything before 2001 is not a real timestamp


class Graph:
    """Thin, typed facade over one Relate connection."""

    def __init__(self, conn: "relate.Connection") -> None:
        self._conn = conn

    # -- raw access -------------------------------------------------------- #
    def run(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict]:
        """Execute Cypher and return rows as plain dicts (nodes/rels -> dicts)."""
        return [row.data() for row in self._conn.execute(cypher, params or {})]

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group statements: all-or-nothing. Used so a sync and its watermark commit together."""
        self._conn.autocommit = False
        try:
            yield
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        finally:
            self._conn.autocommit = True

    # -- schema ------------------------------------------------------------ #
    def ensure_schema(self) -> None:
        for stmt in SCHEMA_STATEMENTS:
            self.run(stmt)

    # -- writes (used by sync.py) ------------------------------------------ #
    def upsert_pages(self, rows: Iterable[dict]) -> None:
        for batch in _batched(rows):
            self.run(UPSERT_PAGES, {"rows": batch})

    def upsert_navigations(self, rows: Iterable[dict]) -> None:
        for batch in _batched(rows):
            self.run(UPSERT_NAVIGATIONS, {"rows": batch})

    def upsert_files(self, rows: Iterable[dict]) -> None:
        for batch in _batched(rows):
            self.run(UPSERT_FILES, {"rows": batch})

    def upsert_downloads(self, rows: Iterable[dict]) -> None:
        for batch in _batched(rows):
            self.run(UPSERT_DOWNLOADS, {"rows": batch})

    def upsert_searches(self, rows: Iterable[dict]) -> None:
        for batch in _batched(rows):
            self.run(UPSERT_SEARCHES, {"rows": batch})

    def get_last_visit_id(self, source: str) -> int:
        rows = self.run(GET_SYNC_STATE, {"source": source})
        return int(rows[0]["last_visit_id"]) if rows and rows[0]["last_visit_id"] is not None else 0

    def set_last_visit_id(self, source: str, last_visit_id: int, synced_at: int) -> None:
        self.run(SET_SYNC_STATE, {"source": source, "last_visit_id": last_visit_id, "synced_at": synced_at})

    def count_files(self) -> int:
        return int(self.run("MATCH (f:File) RETURN count(f) AS n")[0]["n"])

    def stats(self) -> dict[str, int]:
        return {name: int(self.run(q)[0]["n"]) for name, q in STATS}

    # -- reads (used by the MCP server and the CLI) ------------------------ #
    def find_file_origin(
        self,
        filename_query: str,
        limit: int = 3,
        trails_per_file: int = 3,
        *,
        include_context: bool = True,
    ) -> dict:
        """Trace downloaded files back up to MAX_HOPS navigation hops."""
        needle = filename_query.strip().lower()
        params = {
            "needle": needle, "file_limit": limit,
            "gap": SESSION_GAP_SECONDS, "slack": DOWNLOAD_SLACK_SECONDS,
        }
        rows = self.run(FIND_FILE_ORIGIN, params)
        matched_via = "filename"
        if not rows and include_context and needle:
            rows = self.run(FIND_FILE_BY_CONTEXT, params)
            matched_via = "graph_context"

        files: dict[str, dict] = {}
        for r in rows:
            if r["uid"] not in files and len(files) >= limit:
                continue
            f = files.setdefault(r["uid"], {
                "file": {
                    "filename": r["filename"], "path": r["path"], "mime_type": r["mime_type"],
                    "downloaded_at": iso(r["downloaded_at"]), "download_url": r["source_url"],
                },
                "downloaded_from": None if r["page_url"] is None else {
                    "title": _clip(r["page_title"]) or r["page_url"],
                    "url": r["page_url"], "domain": r["page_domain"],
                },
                "matched_via": matched_via,
                "_trails": [],
            })
            if r["urls"]:  # NULL when the source page has no recorded predecessor
                f["_trails"].append(_trail(r["urls"], r["titles"], r["ts"]))

        matches = []
        for f in files.values():
            trails = _drop_subtrails(f.pop("_trails"), anchored_at_end=True)[:trails_per_file]
            for t in trails:
                t["breadcrumb"] = _breadcrumb(t, tail=f"  ⬇  {f['file']['filename']}")
            f["trails"] = trails
            if f["downloaded_from"] is None:
                f["note"] = "The browser did not record which page this file was downloaded from."
            elif not trails:
                f["note"] = "No earlier page recorded in the same session (typed URL, new tab or bookmark)."
            f["_uid"] = next(k for k, v in files.items() if v is f)
            matches.append(f)

        # Connected context: what was searched along each trail, and what the agent saved before.
        self._attach_search_terms([t for m in matches for t in m["trails"]])
        notes_f = self.annotations_for([m["_uid"] for m in matches], kind="File")
        notes_p = self.annotations_for([m["downloaded_from"]["url"] for m in matches if m["downloaded_from"]])
        for m in matches:
            uid = m.pop("_uid")
            ann = notes_f.get(uid) or (notes_p.get(m["downloaded_from"]["url"]) if m["downloaded_from"] else None)
            if ann:
                m["agent_memory"] = ann
        return {"query": filename_query, "matches": matches}

    def export_graph(
        self,
        max_pages: int = 400,
        max_files: int = 150,
        query: str | None = None,
        *,
        max_stories: int = 60,
        pages_per_story: int = 30,
    ) -> dict:
        """
        Export a story-oriented snapshot for the interactive HTML viewer.

        A story is ONE browsing session (consecutive activity with no gap > SESSION_GAP_SECONDS),
        the same rule the agent tools use. Node ids are scoped per session ("s3|<url>"), so a
        page visited in several sessions (mail, a search engine) appears once per story instead
        of gluing unrelated days into one giant blob.

        Budgets: the newest `max_stories` sessions, at most `pages_per_story` pages each (pages on
        a path to a download or starting from a search are kept first), and `max_pages` /
        `max_files` overall. Search-results pages are relabelled with the query (🔍 "term").
        If `query` is given, only sessions whose pages, files or searches match it are kept.
        """
        nav_rows = self.run(EXPORT_NAVIGATIONS, {"limit": max(max_pages * 15, 3_000)})
        dl_rows = self.run(EXPORT_DOWNLOADS, {"limit": max(max_files * 3, 300)})

        # 1. Split activity into sessions on a single time axis (oldest first).
        events = [("nav", int(r["timestamp"] or 0), r) for r in nav_rows if r["src"] != r["dst"]]
        events += [("dl", int(r["timestamp"] or r["downloaded_at"] or 0), r) for r in dl_rows]
        events.sort(key=lambda ev: ev[1])
        sessions: list[dict[str, Any]] = []
        for kind, ts, r in events:
            if not sessions or ts - sessions[-1]["end"] > SESSION_GAP_SECONDS:
                sessions.append({"start": ts, "end": ts, "navs": [], "dls": []})
            s = sessions[-1]
            s["end"] = max(s["end"], ts)
            s["navs" if kind == "nav" else "dls"].append(r)

        all_urls = {r["src"] for r in nav_rows} | {r["dst"] for r in nav_rows} | {r["src"] for r in dl_rows}
        terms = self._search_terms_for(list(all_urls))
        needle = (query or "").strip().lower()

        nodes_out: list[dict[str, Any]] = []
        edges_out: list[dict[str, Any]] = []
        used_pages = used_files = stories_kept = 0

        for idx in range(len(sessions) - 1, -1, -1):            # newest session first
            if stories_kept >= max_stories or used_pages >= max_pages:
                break
            s = sessions[idx]
            pages: dict[str, dict[str, Any]] = {}
            files: dict[str, dict[str, Any]] = {}
            edges: list[tuple[str, str, str, dict]] = []

            def page(url: str, title: str | None, domain: str | None, last_visit: int | None) -> None:
                if url not in pages:
                    t = terms.get(url)
                    pages[url] = {
                        "kind": "page", "url": url, "domain": domain or "",
                        "title": f'🔍 "{t[0]}"' if t else (title or url),
                        "search_terms": t or [],
                        "ts": int(last_visit or 0), "timestamp": iso(last_visit),
                    }

            for r in s["navs"]:
                page(r["src"], r["src_title"], r["src_domain"], r["src_last_visit"])
                page(r["dst"], r["dst_title"], r["dst_domain"], r["dst_last_visit"])
                edges.append((r["src"], r["dst"], "NAVIGATED_TO", r))
            for r in s["dls"]:
                page(r["src"], r["src_title"], r["src_domain"], r["src_last_visit"])
                fid = f"file:{r['dst']}"
                files[fid] = {
                    "kind": "file", "title": r["filename"], "path": r["path"],
                    "mime_type": r["mime_type"], "url": r["source_url"],
                    "domain": r["src_domain"] or "download",
                    "ts": int(r["downloaded_at"] or r["timestamp"] or 0),
                    "timestamp": iso(r["downloaded_at"] or r["timestamp"]),
                }
                edges.append((r["src"], fid, "DOWNLOADED", r))

            if needle:
                blob = " ".join(
                    f"{p['title']} {p['url']} {' '.join(p['search_terms'])}" for p in pages.values()
                ) + " " + " ".join(f"{f['title']} {f['path']}" for f in files.values())
                if needle not in blob.lower():
                    continue

            # 2. Trim big sessions: keep pages leading to downloads / starting from searches first.
            hidden = 0
            if len(pages) > pages_per_story:
                back: dict[str, set[str]] = {}
                for a, b, _, _ in edges:
                    back.setdefault(b, set()).add(a)
                keep: list[str] = []
                frontier = [a for a, b, k, _ in edges if k == "DOWNLOADED"]
                frontier += [u for u, p in pages.items() if p["search_terms"]]
                seen: set[str] = set()
                while frontier and len(keep) < pages_per_story:
                    u = frontier.pop(0)
                    if u in seen or u not in pages:
                        continue
                    seen.add(u)
                    keep.append(u)
                    frontier.extend(back.get(u, ()))
                degree: dict[str, int] = {}
                for a, b, _, _ in edges:
                    degree[a] = degree.get(a, 0) + 1
                    degree[b] = degree.get(b, 0) + 1
                for u in sorted(pages, key=lambda u: degree.get(u, 0), reverse=True):
                    if len(keep) >= pages_per_story:
                        break
                    if u not in seen:
                        seen.add(u)
                        keep.append(u)
                hidden = len(pages) - len(keep)
                pages = {u: pages[u] for u in keep}
            if used_files + len(files) > max_files and files:
                continue

            sid = f"s{idx}"
            local: dict[str, str] = {}
            story_nodes: list[dict[str, Any]] = []
            for key, n in [*pages.items(), *files.items()]:
                nid = f"{sid}|{key}"
                local[key] = nid
                label_src = n["title"] or n.get("domain") or key
                story_nodes.append({**n, "id": nid, "story": sid,
                                    "label": _clip(label_src, 52 if n["kind"] == "page" else 42)})
            story_edges = []
            seen_edges: set[tuple[str, str, str]] = set()
            for a, b, kind, r in edges:
                if a not in local or b not in local or (a, b, kind) in seen_edges:
                    continue
                seen_edges.add((a, b, kind))
                ts = int(r["timestamp"] or 0)
                story_edges.append({
                    "source": local[a], "target": local[b], "kind": kind,
                    "transition": r["transition"] if kind == "NAVIGATED_TO" else "download",
                    "ts": ts, "timestamp": iso(ts),
                })
            if not story_edges:
                continue
            if hidden:
                for n in story_nodes:
                    n["story_hidden_pages"] = hidden
            nodes_out.extend(story_nodes)
            edges_out.extend(story_edges)
            used_pages += len(pages)
            used_files += len(files)
            stories_kept += 1

        # 3. Degree & heat so the UI can highlight hubs (computed inside each story).
        deg_in = {n["id"]: 0 for n in nodes_out}
        deg_out = dict(deg_in)
        dl_out = dict(deg_in)
        for e in edges_out:
            deg_out[e["source"]] += 1
            deg_in[e["target"]] += 1
            if e["kind"] == "DOWNLOADED":
                dl_out[e["source"]] += 1
        for n in nodes_out:
            d = deg_in[n["id"]] + deg_out[n["id"]]
            n.update(in_degree=deg_in[n["id"]], out_degree=deg_out[n["id"]], degree=d,
                     heat=d + 3 * dl_out[n["id"]] + (2 if n["kind"] == "file" else 0))

        return {
            "query": query or "",
            "stats": self.stats(),
            "sessions_total": len(sessions),
            "sessions_shown": stories_kept,
            "top_domains": self.top_connected_domains(limit=10)["domains"],
            "loops": self.open_loops(limit=60, history_days=0)["loops"],
            "nodes": nodes_out,
            "edges": edges_out,
        }

    def trace_research_session(self, keyword: str, limit: int = 5, trails: int = 3) -> dict:
        """For pages matching `keyword`: what led to them, what followed, and files they produced."""
        words = [w for w in keyword.lower().split() if w]
        if not words:
            return {"keyword": keyword, "matches": []}
        seeds, expanded = self._with_variants(FIND_SEED_PAGES, keyword, words, limit)
        params_trails = {"gap": SESSION_GAP_SECONDS, "limit": 25}
        matches = []
        for s in seeds:
            before = [_trail(r["urls"], r["titles"], r["ts"])
                      for r in self.run(TRAILS_BEFORE_PAGE, {"url": s["url"], **params_trails})]
            after = [_trail(r["urls"], r["titles"], r["ts"])
                     for r in self.run(TRAILS_AFTER_PAGE, {"url": s["url"], **params_trails})]
            before = _drop_subtrails(before, anchored_at_end=True)[:trails]
            after = _drop_subtrails(after, anchored_at_end=False)[:trails]
            for t in before:
                t["breadcrumb"] = _breadcrumb(t, mark=-1)
            for t in after:
                t["breadcrumb"] = _breadcrumb(t, mark=0)
            files = self.run(FILES_FROM_PAGE, {"url": s["url"], "limit": 5})
            matches.append({
                "page": {"title": _clip(s["title"]) or s["url"], "url": s["url"],
                         "domain": s["domain"], "last_visit": iso(s["last_visit"])},
                "came_from": before,
                "led_to": after,
                "downloads": [{"filename": f["filename"], "mime_type": f["mime_type"],
                               "downloaded_at": iso(f["downloaded_at"])} for f in files],
            })
        self._attach_search_terms([t for m in matches for t in (*m["came_from"], *m["led_to"])])
        ann = self.annotations_for([m["page"]["url"] for m in matches])
        searched = self._search_terms_for([m["page"]["url"] for m in matches])
        for m in matches:
            if m["page"]["url"] in searched:
                m["page"]["is_results_for"] = searched[m["page"]["url"]]
            if m["page"]["url"] in ann:
                m["agent_memory"] = ann[m["page"]["url"]]
        out = {"keyword": keyword, "matches": matches}
        if expanded:
            out["expanded_to"] = expanded
        return out

    def _with_variants(self, query: str, keyword: str, words: list[str], limit: int) -> tuple[list[dict], list[str]]:
        """
        Run `query` with the literal words; if nothing matches, retry with bilingual / stemmed variants
        (topics.variants: "certificaciones" -> certif, exam, course, academy…) and merge what they find.
        Returns (rows, the variants that matched) so the caller can say what it actually searched for.
        """
        rows = self.run(query, {"words": words, "limit": limit})
        if rows:
            return rows, []
        merged: dict[str, dict] = {}
        used: list[str] = []
        for v in topics.variants(keyword):
            found = self.run(query, {"words": v, "limit": limit})
            if found:
                used.append(" ".join(v))
                for r in found:
                    merged.setdefault(r.get("term") or r["url"], r)
            if len(merged) >= limit:
                break
        ordered = sorted(merged.values(), key=lambda r: -(r.get("last_used") or r.get("last_visit") or 0))
        return ordered[:limit], used

    def top_connected_domains(self, limit: int = 10) -> dict:
        """
        Rank domains by how much they act as bridges. Signals (all session-bounded):
          direct_downloads   - files downloaded from the domain itself
          gateway_downloads  - files downloaded one hop after leaving this domain
          bridge_paths       - times the domain sat in the middle of a cross-domain chain
        bridge_score = bridge_paths + DOWNLOAD_WEIGHT * (direct + gateway)   (a heuristic)
        """
        p = {"gap": SESSION_GAP_SECONDS, "slack": DOWNLOAD_SLACK_SECONDS}
        stats: dict[str, dict[str, int]] = {}
        for query, key in ((DOMAIN_DIRECT_DOWNLOADS, "direct_downloads"),
                           (DOMAIN_GATEWAY_DOWNLOADS, "gateway_downloads"),
                           (DOMAIN_BRIDGE_PATHS, "bridge_paths")):
            for r in self.run(query, p):
                stats.setdefault(r["domain"], {
                    "direct_downloads": 0, "gateway_downloads": 0, "bridge_paths": 0,
                })[key] = int(r[key])
        ranked = []
        for domain, s in stats.items():
            score = s["bridge_paths"] + DOWNLOAD_WEIGHT * (s["direct_downloads"] + s["gateway_downloads"])
            ranked.append({"domain": domain, **s, "bridge_score": score})
        ranked.sort(key=lambda d: d["bridge_score"], reverse=True)
        return {"domains": ranked[:limit]}


    # -- search context ------------------------------------------------------ #
    def _search_terms_for(self, urls: Sequence[str]) -> dict[str, list[str]]:
        urls = sorted(set(u for u in urls if u))
        if not urls:
            return {}
        return {r["url"]: sorted(r["terms"]) for r in self.run(SEARCHES_FOR_URLS, {"urls": urls})}

    def _attach_search_terms(self, trails: list[dict]) -> None:
        """Mark trail pages that are search-results pages and prefix the breadcrumb with the query."""
        terms = self._search_terms_for([p["url"] for t in trails for p in t["pages"]])
        for t in trails:
            found: list[str] = []
            for p in t["pages"]:
                if p["url"] in terms:
                    p["search_terms"] = terms[p["url"]]
                    found.extend(x for x in terms[p["url"]] if x not in found)
            if found:
                t["searched_for"] = found
                t["breadcrumb"] = "🔍 " + " / ".join(f'"{x}"' for x in found) + " → " + t["breadcrumb"]

    def find_searches(self, keyword: str, limit: int = 5) -> dict:
        """Searches containing all words of `keyword`, and where each one led (same session)."""
        words = [w for w in keyword.lower().split() if w]
        if not words:
            return {"keyword": keyword, "searches": []}
        rows, expanded = self._with_variants(FIND_SEARCHES, keyword, words, limit * 3)
        out: list[dict] = []
        seen: set[str] = set()
        for r in rows:
            if r["term"] in seen:
                continue
            seen.add(r["term"])
            after = [_trail(x["urls"], x["titles"], x["ts"]) for x in
                     self.run(TRAILS_AFTER_PAGE, {"url": r["url"], "gap": SESSION_GAP_SECONDS, "limit": 25})]
            after = _drop_subtrails(after, anchored_at_end=False)[:3]
            downloads: list[dict] = []
            for t in after:
                t["breadcrumb"] = f'🔍 "{r["term"]}" → ' + _breadcrumb(t)
                for pg in t["pages"]:
                    for f in self.run(FILES_FROM_PAGE, {"url": pg["url"], "limit": 3}):
                        item = {"filename": f["filename"], "path": f["path"],
                                "downloaded_at": iso(f["downloaded_at"]), "from_page": pg["title"]}
                        if item not in downloads:
                            downloads.append(item)
            out.append({"term": r["term"], "searched_at": iso(r["last_used"]),
                        "results_page": r["url"], "led_to": after, "downloads": downloads})
            if len(out) >= limit:
                break
        res = {"keyword": keyword, "searches": out}
        if expanded:
            res["expanded_to"] = expanded
        return res

    # -- timeline ------------------------------------------------------------ #
    def timeline(self, start: str | None = None, end: str | None = None, limit: int = 10) -> dict:
        """Group browsing between `start` and `end` into sessions (gap > SESSION_GAP_SECONDS = new one)."""
        end_ts = parse_when(end) or int(time.time())
        start_ts = parse_when(start) or end_ts - 86_400
        if start_ts >= end_ts:
            return {"error": "start must be before end"}
        max_rows = 5_000
        navs = self.run(TIMELINE_NAVIGATIONS, {"start": start_ts, "end": end_ts, "max_rows": max_rows})
        dls = self.run(TIMELINE_DOWNLOADS, {"start": start_ts, "end": end_ts})

        sessions: list[dict] = []
        for e in navs:
            if not sessions or e["ts"] - sessions[-1]["end"] > SESSION_GAP_SECONDS:
                sessions.append({"start": e["ts"], "end": e["ts"], "pages": {}, "downloads": []})
            s = sessions[-1]
            s["end"] = e["ts"]
            for url, title, dom in ((e["src"], e["src_title"], e["src_domain"]),
                                    (e["dst"], e["dst_title"], e["dst_domain"])):
                s["pages"].setdefault(url, {"title": _clip(title) or url, "url": url, "domain": dom or ""})
        for d in dls:
            home = None
            for s in sessions:
                if s["start"] - SESSION_GAP_SECONDS <= d["ts"] <= s["end"] + SESSION_GAP_SECONDS:
                    home = s
            if home is None:
                home = {"start": d["ts"], "end": d["ts"], "pages": {}, "downloads": []}
                sessions.append(home)
            home["pages"].setdefault(d["page_url"], {"title": _clip(d["page_title"]) or d["page_url"],
                                                    "url": d["page_url"], "domain": d["domain"] or ""})
            home["downloads"].append({"filename": d["filename"], "path": d["path"], "at": iso(d["ts"])})
        sessions.sort(key=lambda s: s["start"])

        terms = self._search_terms_for([u for s in sessions for u in s["pages"]])
        out: list[dict] = []
        for s in sessions[-limit:]:
            pages = list(s["pages"].values())
            dom_count: dict[str, int] = {}
            for p in pages:
                if p["domain"]:
                    dom_count[p["domain"]] = dom_count.get(p["domain"], 0) + 1
            searched = []
            for p in pages:
                for t in terms.get(p["url"], []):
                    if t not in searched:
                        searched.append(t)
            path = [p["title"] for p in pages[:8]]
            summary = " → ".join(path) + (f" … (+{len(pages) - 8} more)" if len(pages) > 8 else "")
            out.append({
                "start": iso(s["start"]), "end": iso(s["end"]),
                "minutes": round((s["end"] - s["start"]) / 60, 1),
                "pages_visited": len(pages),
                "top_domains": sorted(dom_count, key=dom_count.get, reverse=True)[:3],
                "searched_for": searched,
                "downloads": s["downloads"],
                "summary": summary,
                "pages": pages[:12],
                "last_pages": pages[-4:],
            })
        return {
            "from": iso(start_ts), "to": iso(end_ts),
            "sessions_found": len(sessions), "sessions": out,
            **({"note": f"Window has more than {max_rows} navigations; narrow it for full detail."}
               if len(navs) >= max_rows else {}),
        }

    # -- pick up where you left off ------------------------------------------- #
    _RESUME_STOP = frozenset((
        "the and for with from that this what when where which how why best free online tutorial guide learn "
        "para con los las que como cómo por del una unos unas sobre desde gratis mejor mejores near with without into "
        "your you not google search buscar gemini chatgpt claude youtube wikipedia reddit twitter facebook linkedin "
        "gmail whatsapp amazon netflix mercadolibre aliexpress").split())
    _RESUME_MAX_SESSIONS = 12     # a word in more sessions than this is a habit or a site, not a topic you can pick up

    def _left_off_after_search(self, terms: list[str]) -> list[dict]:
        """Where the most recent search of a topic led: its results page was followed by these pages (up to 3 hops).

        A browsing session can last days, so its last page says little about a topic; the path that followed the
        topic's own last search does."""
        best: tuple[str, list[dict]] = ("", [])
        for term in terms[:8]:
            try:
                found = self.find_searches(term, limit=3).get("searches", [])
            except Exception:
                continue
            for s in found:
                if s["term"] not in terms or not s.get("led_to"):
                    continue
                path = max(s["led_to"], key=lambda x: x.get("last_hop_at", ""))["pages"]
                path = [p for p in path if not loops._SEARCH_PAGE.search(p.get("url", ""))]
                if path and s["searched_at"] > best[0]:
                    best = (s["searched_at"], [{"title": p["title"], "url": p["url"]} for p in path])
        return best[1]

    def resume_candidates(self, days: int = 45, limit: int = 4, now: float | None = None, lang: str = "en") -> dict:
        """Topics the user worked on over one or more sessions and then left for a day or more, ranked.

        A topic is anchored on one meaningful word that shows up in the searches of 2+ sessions ("machine" in
        "types of machine learning" and "supervised vs unsupervised machine learning"). Anchoring on a word, not on
        chains of overlapping searches, keeps unrelated activity from merging into one giant topic. Each candidate
        says where the last session stopped, so an agent can ask "want to pick up X or Y?" and then call
        `find_searches` / `trace_research_session` for the one they pick.
        """
        import re
        from datetime import datetime
        now = time.time() if now is None else now
        lang = loops.lang_of(lang)
        days = max(2, min(int(days), 120))
        sessions = self.timeline(start=f"{days}d", end="now", limit=1000).get("sessions", [])

        def words(text: str) -> set[str]:
            text = re.sub(r"https?://\S+|www\.\S+", " ", text.lower())      # a pasted URL is not a topic
            return {w for w in re.findall(r"[^\W\d_]{4,}", text) if w not in self._RESUME_STOP}   # letters only: no years or ids

        by_word: dict[str, dict[int, set[str]]] = {}                 # word -> {session index -> its searches with it}
        for i, s in enumerate(sessions):
            for term in s.get("searched_for", []):
                for w in words(term):
                    by_word.setdefault(w, {}).setdefault(i, set()).add(term)

        topics: dict[frozenset, dict] = {}
        for w, per_session in by_word.items():
            idx = frozenset(per_session)
            if len(idx) > self._RESUME_MAX_SESSIONS:
                continue
            t = topics.setdefault(idx, {"words": set(), "terms": set()})   # words with the same sessions are one topic
            t["words"].add(w)
            for terms in per_session.values():
                t["terms"] |= terms

        pending = None
        ranked: list[tuple[float, frozenset, dict]] = []
        for idx, t in topics.items():
            ss = sorted((sessions[i] for i in idx), key=lambda x: x["start"])
            last = ss[-1]
            idle = (now - datetime.fromisoformat(last["end"]).timestamp()) / 86_400
            active_days = sorted({x["start"][:10] for x in ss})
            if idle < 1 or (len(active_days) < 2 and last["pages_visited"] < 5):
                continue                                         # still on it, or a one-off look
            # where it stopped: the last page of that session that is about the topic, else its last page
            pool = [p for p in (last.get("pages") or []) + (last.get("last_pages") or [])
                    if not loops._SEARCH_PAGE.search(p.get("url", ""))]
            seen_urls = set()
            pool = [p for p in pool if not (p["url"] in seen_urls or seen_urls.add(p["url"]))]
            shown = pool[-3:]
            where = shown[-1] if shown else (last.get("pages") or [{}])[-1]
            if pending is None:
                pending = self.open_loops(limit=100, now=now, lang=lang).get("loops", [])
            related = [{"title": l["title"], "idle": l["idle"]} for l in pending
                       if len(t["words"] & words(f"{l['title']} {l['url']}")) >= min(2, len(t["words"]))][:3]
            n_pages = sum(x["pages_visited"] for x in ss)
            score = len(active_days) * 3 + min(n_pages, 30) / 6 + (1 if related else 0) - min(idle, 30) / 15
            ranked.append((score, idx, {
                # the phrasing that carries most of the topic's words (tie: the shortest) names it best
                "topic": min(t["terms"], key=lambda x: (-len(t["words"] & words(x)), len(x), x)),
                "searches": sorted(t["terms"], key=len)[:4],
                "_terms": sorted(t["terms"]),
                "working_days": len(active_days),
                "sessions": len(ss),
                "pages_visited": n_pages,
                "first_worked_on": ss[0]["start"], "last_worked_on": last["end"],
                "idle_days": round(idle, 1),
                "idle": loops.human_age(idle * 86_400, lang),
                "left_off_at": {"title": where.get("title", ""), "url": where.get("url", "")},
                "last_pages": [{"title": p["title"], "url": p["url"]} for p in shown],
                "downloads": [d["filename"] for x in ss for d in x.get("downloads", [])][-3:],
                "pending_tabs": related,
            }))

        ranked.sort(key=lambda r: -r[0])
        out: list[dict] = []
        taken: list[tuple[frozenset, set]] = []
        for _, idx, c in ranked:
            terms = set(c["_terms"])
            if any(len(idx & o_idx) / len(idx) >= 0.6 or terms & o_terms for o_idx, o_terms in taken):
                continue                                         # the same story as a better-ranked topic
            taken.append((idx, terms))
            out.append(c)
            if len(out) >= max(1, min(int(limit), 10)):
                break
        for c in out:
            terms = c.pop("_terms")
            stop = self._left_off_after_search(terms)
            if stop:
                c["left_off_at"] = {"title": stop[-1]["title"], "url": stop[-1]["url"]}
                c["last_pages"] = stop[-3:]
            n = c["working_days"]
            days_txt = f"{n} día" + ("s" if n != 1 else "") if lang == "es" else f"{n} day" + ("s" if n != 1 else "")
            c["summary"] = loops.msg("resume_item", lang, topic=c["topic"], days=days_txt, idle=c["idle"],
                                     where=c["left_off_at"]["title"][:70] or "…")
        names = [c["topic"] for c in out[:3]]
        key = {0: None, 1: "resume_ask_one", 2: "resume_ask_two"}.get(len(names), "resume_ask_many")
        ask = loops.msg(key, lang, **dict(zip("abc", names))) if key else loops.msg("resume_none", lang)
        return {"candidates": out, "ask": ask,
                "how": "a topic = one word found in the searches of 2+ sessions (or one deep session), idle >= 1 day, "
                       "words in more than 12 sessions ignored; ranked by days worked, pages and recency"}

    # -- connections ----------------------------------------------------------- #
    def resolve(self, text: str, kinds: Sequence[str] = ("Page", "File", "Search"), limit: int = 5) -> list[dict]:
        """Candidates for a free-text reference (URL, file name, title words or search term). Exact first."""
        raw = text.strip()
        params = {"raw": raw, "needle": raw.lower(), "limit": limit}
        queries = {"Page": RESOLVE_PAGES, "File": RESOLVE_FILES, "Search": RESOLVE_SEARCHES}
        found: list[dict] = []
        for k in kinds:
            found.extend(self.run(queries[k], params))
        found.sort(key=lambda r: (not r["exact"], -(r["ts"] or 0)))
        return [{"kind": r["kind"], "key": r["key"], "title": _clip(r["title"]) or r["key"],
                 "location": r["location"], "exact": bool(r["exact"]), "when": iso(r["ts"])} for r in found]

    def find_connection(self, a: str, b: str, max_hops: int = 6) -> dict:
        """Shortest chain of navigations / downloads / searches linking two things, in any direction."""
        ends = []
        for label, text in (("from", a), ("to", b)):
            cands = self.resolve(text)
            if not cands:
                return {"error": f"Nothing in the graph matches {label}={text!r}."}
            ends.append(cands)
        src, dst = ends[0][0], ends[1][0]
        if (src["kind"], src["key"]) == (dst["kind"], dst["key"]):
            return {"error": "Both ends resolve to the same node; be more specific.",
                    "from_candidates": ends[0], "to_candidates": ends[1]}
        rows = self.run(_shortest_path_query(src["kind"], dst["kind"], max_hops), {"a": src["key"], "b": dst["key"]})
        base = {"from": src, "to": dst,
                "from_alternatives": ends[0][1:3], "to_alternatives": ends[1][1:3]}
        if not rows:
            return {**base, "connected": False,
                    "note": f"No chain of at most {max_hops} hops links them."}
        nodes, rels = rows[0]["nodes"], rows[0]["rels"]
        icon = {"Search": "🔍 ", "File": "📄 ", "Page": ""}
        parts = [icon[nodes[0]["kind"]] + (_clip(nodes[0]["title"]) or nodes[0]["key"])]
        steps = []
        for i, r in enumerate(rels):
            forward = r["src"] == nodes[i]["key"]
            nxt = nodes[i + 1]
            parts.append((" → " if forward else " ← ") + icon[nxt["kind"]] + (_clip(nxt["title"]) or nxt["key"]))
            steps.append({"type": r["type"], "direction": "forward" if forward else "backward",
                          "at": iso(r["ts"]), "from": nodes[i]["key"], "to": nxt["key"]})
        stamps = [r["ts"] for r in rels if r["ts"] is not None]
        span = (max(stamps) - min(stamps)) if stamps else 0
        return {**base, "connected": True, "hops": len(rels),
                "breadcrumb": "".join(parts),
                "time_span_hours": round(span / 3600, 1),
                "single_session": span <= SESSION_GAP_SECONDS * max(1, len(rels)),
                "steps": steps}

    # -- raw read-only Cypher for agents -------------------------------------- #
    def run_read_only(self, query: str, params: dict | None = None, limit: int = 100) -> dict:
        err = check_read_only_cypher(query)
        if err:
            return {"error": err}
        limit = max(1, min(int(limit), MAX_CYPHER_ROWS))
        try:
            cur = self._conn.execute(query, params or {})
            rows = []
            truncated = False
            for i, row in enumerate(cur):
                if i >= limit:
                    truncated = True
                    break
                rows.append(_json_safe(row.data()))
        except relate.RelateError as exc:
            return {"error": f"Cypher error: {exc}"}
        return {"rows": rows, "row_count": len(rows), "truncated": truncated}

    def schema_info(self) -> dict:
        labels = [r["label"] for r in self.run("CALL db.labels() YIELD label RETURN label")]
        node_counts, props = {}, {}
        for lb in labels:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", lb):
                continue
            node_counts[lb] = int(self.run(f"MATCH (n:{lb}) RETURN count(n) AS n")[0]["n"])
            sample = self.run(f"MATCH (n:{lb}) RETURN keys(n) AS k LIMIT 25")
            props[lb] = sorted({k for r in sample for k in r["k"]})
        rels = {r["t"]: int(r["c"]) for r in self.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c")}
        return {
            "node_labels": node_counts,
            "node_properties": props,
            "relationship_types": rels,
            "patterns": [
                "(:Page)-[:NAVIGATED_TO {visit_id, timestamp, transition}]->(:Page)",
                "(:Page)-[:DOWNLOADED {timestamp}]->(:File)",
                "(:Search)-[:RESULTED_IN]->(:Page)",
                "(:Note)-[:ABOUT]->(:Page|:File)",
                "(:Page|:File)-[:TAGGED]->(:Tag)",
                "(:Project)-[:INCLUDES {added_at}]->(:Page|:File)",
                "(:Tab {status: open|parked|done|gone, kind})-[:SHOWS]->(:Page)",
                "(:Reminder {text, due_at, status})-[:ABOUT]->(:Page|:File)",
            ],
            "conventions": [
                "Timestamps are integer Unix seconds (UTC). 30 min = 1800.",
                "One NAVIGATED_TO edge per real visit: the same link can repeat across months. When "
                "following multi-hop chains, require each hop to be at-or-after the previous one and "
                f"within {SESSION_GAP_SECONDS} s, or you will stitch unrelated days together.",
                "Page.domain has 'www.' stripped. Search.term is lower-case with single spaces.",
                f"run_cypher is read-only and returns at most {MAX_CYPHER_ROWS} rows; add LIMIT.",
            ],
            "examples": [{"question": q, "cypher": c} for q, c in SCHEMA_EXAMPLES],
        }

    # -- agent memory layer ------------------------------------------------- #
    def _resolve_target(self, target: str) -> dict:
        cands = self.resolve(target, kinds=("Page", "File"), limit=6)
        exact = [c for c in cands if c["exact"]]
        if len(exact) == 1:
            return {"ok": exact[0]}
        if len(cands) == 1:
            return {"ok": cands[0]}
        if not cands:
            return {"error": f"No page or downloaded file matches {target!r}."}
        return {"error": f"{target!r} is ambiguous; call again with an exact URL or file name.",
                "candidates": cands}

    def annotate(self, target: str, note: str = "", tags: Sequence[str] = (),
                 project: str = "", project_description: str = "") -> dict:
        note, project = note.strip(), project.strip()
        tags = sorted({" ".join(t.lower().split()) for t in tags if t and t.strip()})
        if not (note or tags or project):
            return {"error": "Give at least one of note, tags or project."}
        res = self._resolve_target(target)
        if "error" in res:
            return res
        node = res["ok"]
        kind, key, now = node["kind"], node["key"], int(time.time())
        saved: dict[str, Any] = {"target": node}
        with self.transaction():
            if note:
                nid = str(uuid.uuid4())
                self.run(_annotate_note_query(kind), {"key": key, "id": nid, "text": note, "now": now})
                saved["note_id"] = nid
            if tags:
                self.run(_annotate_tags_query(kind), {"key": key, "tags": tags})
                saved["tags"] = tags
            if project:
                self.run(_annotate_project_query(kind), {"key": key, "project": project, "now": now,
                                                         "description": project_description.strip()})
                saved["project"] = project
        return {"saved": saved}

    def annotations_for(self, keys: Sequence[str], kind: str = "Page") -> dict[str, dict]:
        keys = sorted(set(k for k in keys if k))
        if not keys:
            return {}
        q = ANNOTATIONS_FOR_FILES if kind == "File" else ANNOTATIONS_FOR_PAGES
        out = {}
        for r in self.run(q, {"keys": keys}):
            ann = {k: sorted(r[k]) for k in ("notes", "tags", "projects") if r[k]}
            if ann:
                out[r["key"]] = ann
        return out

    def recall(self, query: str = "", tag: str = "", project: str = "", limit: int = 20) -> dict:
        """Everything the agent saved, optionally filtered; with graph-suggested additions for a project."""
        items: dict[str, dict] = {}

        def item(r: dict) -> dict:
            return items.setdefault(r["key"], {"kind": r["kind"], "title": _clip(r["title"]) or r["key"],
                                               "location": r["location"], "notes": [], "tags": [], "projects": []})
        for r in self.run(RECALL_NOTES):
            item(r)["notes"].append({"id": r["id"], "text": r["text"], "created_at": iso(r["created_at"])})
        for r in self.run(RECALL_TAGS):
            item(r)["tags"].append(r["tag"])
        projects: dict[str, str] = {}
        for r in self.run(RECALL_PROJECTS):
            item(r)["projects"].append(r["project"])
            projects[r["project"]] = r["description"] or ""

        tag_n, proj_n, words = tag.strip().lower(), project.strip(), [w for w in query.lower().split() if w]

        def keep(key: str, it: dict) -> bool:
            if tag_n and tag_n not in it["tags"]:
                return False
            if proj_n and proj_n not in it["projects"]:
                return False
            hay = " ".join([key, it["title"], it["location"] or "", *it["tags"], *it["projects"],
                            *(n["text"] for n in it["notes"])]).lower()
            return all(w in hay for w in words)

        hits = [it for k, it in items.items() if keep(k, it)]
        hits.sort(key=lambda it: max([n["created_at"] or "" for n in it["notes"]] or [""]), reverse=True)
        result: dict[str, Any] = {
            "items": hits[:limit], "total": len(hits),
            "all_projects": [{"name": k, "description": v} for k, v in sorted(projects.items())],
            "all_tags": sorted({t for it in items.values() for t in it["tags"]}),
        }
        if proj_n:
            result["suggested_additions"] = [
                {"kind": r["kind"], "title": _clip(r["title"]) or r["key"], "location": r["location"],
                 "linked_items": int(r["links"])}
                for r in self.run(PROJECT_NEIGHBORS, {"project": proj_n, "limit": 10})
            ]
        return result

    def forget(self, note_id: str = "", target: str = "", tag: str = "", project: str = "") -> dict:
        """Remove agent annotations. Never touches pages, files, navigations or downloads."""
        note_id, target, project = note_id.strip(), target.strip(), project.strip()
        tag = " ".join(tag.lower().split())
        with self.transaction():
            if note_id:
                n = self.run(FORGET_NOTE, {"id": note_id})
                return {"removed_notes": int(n[0]["n"]) if n else 0}
            if target:
                res = self._resolve_target(target)
                if "error" in res:
                    return res
                kind, key = res["ok"]["kind"], res["ok"]["key"]
                if tag:
                    n = self.run(_untag_query(kind), {"key": key, "tag": tag})
                    return {"untagged": int(n[0]["n"]) if n else 0}
                if project:
                    n = self.run(_unproject_query(kind), {"key": key, "project": project})
                    return {"removed_from_project": int(n[0]["n"]) if n else 0}
                return {"error": "With target, also give tag or project to remove."}
            if tag:
                n = self.run(FORGET_TAG, {"tag": tag})
                return {"deleted_tags": int(n[0]["n"]) if n else 0}
            if project:
                n = self.run(FORGET_PROJECT, {"project": project})
                return {"deleted_projects": int(n[0]["n"]) if n else 0}
        return {"error": "Give note_id, tag, project, or target plus tag/project."}


    # -- open loops (tabs) and reminders --------------------------------- #
    def save_tabs(self, tabs: Sequence[dict], close: bool = False, now: float | None = None) -> dict:
        """Store a snapshot of the browser's open tabs. With close=True they are marked 'parked'
        (saved, about to be closed). Returns the URLs that were saved, so the caller only closes those."""
        now = int(time.time() if now is None else now)
        rows, skipped, seen = [], 0, set()
        for t in tabs:
            raw = str(t.get("url") or "")
            url = loops.normalize_url(raw)
            if not loops.is_trackable(url) or url in seen:
                skipped += 1
                continue
            seen.add(url)
            title = _clip(str(t.get("title") or ""), 200) or url
            rows.append({"url": url, "title": title, "domain": loops.domain_of(url),
                         "kind": loops.classify(url, title), "pinned": bool(t.get("pinned")),
                         "last_access": _secs(t.get("lastAccessed") or t.get("last_access")) or now,
                         # Only tabs the extension will really close become 'parked': not pinned or audible ones,
                         # and not ones whose URL had a secret redacted (they couldn't be reopened from the graph).
                         "close": bool(close) and not t.get("pinned") and not t.get("audible")
                                  and url == raw.split("#", 1)[0]})
        with self.transaction():
            saved = [r["url"] for r in self.run(UPSERT_TABS, {"rows": rows, "now": now, "close": bool(close)})] if rows else []
            gone = self.run(MARK_TABS_GONE, {"urls": [r["url"] for r in rows], "now": now})
            self._archive_stale(now)
        closable = {r["url"] for r in rows if r["close"]}
        saved = [u for u in saved if u in closable] if close else saved     # the caller closes exactly these
        return {"saved": saved, "saved_count": len(rows) if close else len(saved), "parked_count": len(closable),
                "skipped": skipped, "closed_by_hand": int(gone[0]["n"]) if gone else 0,
                "parked": bool(close)}


    def _loop_context(self, urls: Sequence[str]) -> dict[str, dict]:
        """For each tab URL: the search that led to it (same session), files downloaded from it, notes."""
        ctx: dict[str, dict] = {u: {} for u in urls}
        for u in urls:
            rows = self.run(TRAILS_BEFORE_PAGE, {"url": u, "gap": SESSION_GAP_SECONDS, "limit": 1})
            trail_urls = rows[0]["urls"] if rows else []
            terms = self._search_terms_for([*trail_urls, u])
            found = [t for x in [*trail_urls, u] for t in terms.get(x, [])]
            if found:
                ctx[u]["searched_for"] = list(dict.fromkeys(found))
            if trail_urls:
                ctx[u]["came_from"] = _clip(rows[0]["titles"][0] or trail_urls[0], 80)
            files = self.run(FILES_FROM_PAGE, {"url": u, "limit": 5})
            if files:
                ctx[u]["downloads"] = [f["filename"] for f in files][:5]
        for u, ann in self.annotations_for(urls, "Page").items():
            ctx[u]["agent_memory"] = ann
        return ctx


    def _archive_stale(self, now: float) -> int:
        """Reading / video / other loops nobody looked at for 30 days stop being loops."""
        stale = [t["url"] for t in self.run(LIST_TABS, {"statuses": ["open", "parked"]})
                 if loops.is_archivable(t, now)]
        if stale:
            self.run(ARCHIVE_TABS, {"urls": stale, "now": int(now)})
        return len(stale)

    def history_candidates(self, kind: str = "", days: int = 14, limit: int = 8,
                           now: float | None = None, lang: str = "en") -> list[dict]:
        """
        Likely open loops found in plain history (no extension needed): course / certification, form /
        application and cart pages visited in the last `days`, grouped by site. `known` says whether the
        user already told us something about them (a note, tag, reminder or saved tab).
        """
        now = time.time() if now is None else now
        kind = loops.normalize_kind(kind)
        rows = self.run(RECENT_PAGES, {"since": int(now - days * 86400), "limit": 6000})
        tabbed = {r["url"] for r in self.run(ALL_TAB_URLS)}
        reminded = {r["location"] for r in self.run(ALL_REMINDER_TARGETS) if r["location"]}
        groups: dict[str, dict] = {}
        for r in rows:
            url, title = r["url"], r["title"] or ""
            k = loops.classify(url, title)
            if not loops.is_history_candidate(k, url, title) or (kind and k != kind) or url in tabbed:
                continue                    # saved tabs are listed on their own
            domain = r["domain"] or loops.domain_of(url)
            g = groups.setdefault(loops.site_key(domain), {
                "site": loops.site_key(domain), "domain": domain, "kind": k, "last": r["last_visit"] or 0,
                "titles": [], "urls": [], "first_url": {}})
            g["urls"].append(url)
            if title and title not in g["titles"]:
                g["titles"].append(title)
                g["first_url"][title] = url         # rows are newest first: the latest page with that title
        ann = self.annotations_for([u for g in groups.values() for u in g["urls"]])
        out = []
        for g in groups.values():
            notes = [ann[u] for u in g["urls"] if u in ann]
            tags = {t.lower() for a in notes for t in a.get("tags", [])}
            if tags & {"done", "hecho", "finished", "terminado", "ignore", "ignorar"}:
                continue                    # the user said it's over
            _, emoji, prio, _ = loops.KINDS[g["kind"]]
            head = loops.headline(g["titles"])
            best = next((g["first_url"][t] for t in g["titles"] if loops._split_title(t)[0] == head), g["urls"][0])
            out.append({
                "site": g["site"], "name": loops.site_name(g["titles"], g["domain"]), "title": head, "url": best,
                "kind": g["kind"], "kind_label": loops.kind_label(g["kind"], lang),
                "emoji": emoji, "priority": prio, "pages_seen": len(g["urls"]),
                "examples": [{"title": _clip(t, 90)} for t in g["titles"][:3]],
                "last_visit": iso(g["last"]), "idle": loops.human_age(now - g["last"], lang),
                "known": bool(notes) or any(u in tabbed or u in reminded for u in g["urls"]),
                "notes": [n for a in notes for n in a.get("notes", [])][:2],
            })
        # Two sites, one program: "McKinsey Academy" (links.mckinsey.com) vs "McKinsey.Org Forward Program -
        # McKinsey Academy" (mckinsey.org). Fold a group whose title is just another group's name into it.
        by_name = {x["name"].lower(): x for x in out}
        for x in list(out):
            host = by_name.get((x["title"] or "").lower())
            if host is not None and host is not x and x in out:
                host["pages_seen"] += x["pages_seen"]
                host["known"] = host["known"] or x["known"]
                host["last_visit"] = max(host["last_visit"] or "", x["last_visit"] or "")
                out.remove(x)
        out.sort(key=lambda x: (-x["priority"], -(datetime.fromisoformat(x["last_visit"]).timestamp() if x["last_visit"] else 0)))
        return out[:limit]

    def open_loops(self, kind: str = "", include_done: bool = False, limit: int = 30,
                   now: float | None = None, lang: str = "en", history_days: int = 14) -> dict:
        """Pending tabs ranked by importance and staleness, with graph context, plus pending reminders."""
        now = time.time() if now is None else now
        lang = loops.lang_of(lang)
        kind = loops.normalize_kind(kind)
        statuses = ["open", "parked"] + (["done", "archived"] if include_done else [])
        tabs = [t for t in self.run(LIST_TABS, {"statuses": statuses}) if not loops.is_tab_noise(t)]
        archived = 0
        if not include_done:      # read-only callers can't archive, so filter here too
            archived = sum(1 for t in tabs if loops.is_archivable(t, now))
            tabs = [t for t in tabs if not loops.is_archivable(t, now)]
        if kind:
            tabs = [t for t in tabs if t["kind"] == kind]
        tabs.sort(key=lambda t: (t["status"] in ("done", "archived"), -loops.priority(t), loops.idle_since(t)))
        tabs = tabs[:limit]
        ctx = self._loop_context([t["url"] for t in tabs])
        out = []
        for t in tabs:
            t["context"] = ctx.get(t["url"], {})
            _, emoji, prio, _ = loops.KINDS.get(t["kind"] or "other", loops.KINDS["other"])
            out.append({
                "id": f"tab:{t['url']}", "url": t["url"], "title": t["title"], "domain": t["domain"],
                "kind": t["kind"], "kind_label": loops.kind_label(t["kind"] or "other", lang), "emoji": emoji,
                "priority": prio, "status": t["status"],
                "idle": loops.human_age(now - loops.idle_since(t), lang), "last_looked_at": iso(loops.idle_since(t)),
                "parked_at": iso(t["parked_at"]),
                "snoozed_until": iso(t["snooze_until"]) if (t["snooze_until"] or 0) > now else None,
                "due": loops.is_due(t, now), "nudge": loops.nudge_text(t, now, lang), "context": t["context"],
            })
        reminders = [
            {"id": f"rem:{r['id']}", "text": r["text"], "due_at": iso(r["due_at"]), "overdue": (r["due_at"] or 0) <= now,
             "status": r["status"], "about": {"kind": r["kind"], "title": r["title"], "location": r["location"]}}
            for r in self.run(LIST_REMINDERS, {"statuses": ["pending", "sent"] + (["done"] if include_done else [])})
        ]
        counts: dict[str, int] = {}
        for x in out:
            counts[x["kind"]] = counts.get(x["kind"], 0) + 1
        res = {"loops": out, "by_kind": counts, "reminders": reminders, "archived": archived,
               "note": "Tabs come from the browser extension (Save / Save & close). 'parked' = saved and closed. "
                       "Reading/video/other loops untouched for 30 days are archived (include_done=true shows them)."}
        if history_days:
            hist = self.history_candidates(kind=kind, days=history_days, now=now, lang=lang)
            res["recent_in_history"] = hist
            unknown = [h for h in hist if not h["known"]]
            if unknown:
                res["ask_user"] = loops.ask_priority_question([h["name"] for h in unknown[:3]], lang)
            res["note"] += (" recent_in_history = course / form / cart pages from the last "
                            f"{history_days} days, found in plain history; 'known' = the user already gave a note, "
                            "tag or reminder. History can't tell what matters or when it's due: if ask_user is "
                            "present, ask it (once), then save the answer with remind_me (deadline) or annotate "
                            "(priority; tag 'done' to drop it).")
        return res

    def remind(self, target: str, text: str, when: str, now: float | None = None) -> dict:
        text = " ".join((text or "").split())
        if not text:
            return {"error": "Give the reminder text (what to tell the user)."}
        due = parse_due(when, now=now)
        res = self._resolve_target(target)
        if "error" in res:
            return res
        node, rid = res["ok"], str(uuid.uuid4())
        self.run(_create_reminder_query(node["kind"]), {"key": node["key"], "id": rid, "text": text, "due": due,
                                                        "now": int(time.time() if now is None else now)})
        return {"saved": {"id": f"rem:{rid}", "text": text, "due_at": iso(due), "about": node}}


    def resolve_loop(self, loop_id: str, action: str = "done", days: float = 1,
                      now: float | None = None) -> dict:
        now = int(time.time() if now is None else now)
        action = (action or "done").lower()
        if action not in ("done", "snooze"):
            return {"error": "action must be 'done' or 'snooze'."}
        until = int(now + max(0.01, float(days)) * loops.DAY)
        if loop_id.startswith("tab:"):
            q, params = (TAB_DONE, {"url": loop_id[4:], "now": now}) if action == "done" else \
                        (TAB_SNOOZE, {"url": loop_id[4:], "until": until})
        elif loop_id.startswith("rem:"):
            q, params = (REMINDER_DONE, {"id": loop_id[4:], "now": now}) if action == "done" else \
                        (REMINDER_SNOOZE, {"id": loop_id[4:], "until": until})
        else:
            return {"error": "loop_id must start with 'tab:' or 'rem:' (ids come from list_open_loops)."}
        if not self.run(q, params):
            return {"error": f"No loop with id {loop_id!r}."}
        return {"ok": True, "id": loop_id, "action": action, **({"until": iso(until)} if action == "snooze" else {})}


    def loop_threads(self, kind: str = "", max_hops: int = 4, limit: int = 30,
                     now: float | None = None, lang: str = "en") -> dict:
        """Group pending items into threads: two items share a thread when the graph links them by a short
        path of navigations / searches / downloads / project membership. Seven tabs can be two tasks."""
        lang = loops.lang_of(lang)
        data = self.open_loops(kind=kind, limit=limit, now=now, lang=lang, history_days=0)
        items = data["loops"]
        urls = [x["url"] for x in items]
        hops = max(1, min(int(max_hops), 6))
        radius = (hops + 1) // 2
        start = {r["url"]: r["id"] for r in self.run(LOOP_START_NODES, {"urls": urls})} if urls else {}
        # reach[node_id][url] = (depth, parent_id): how each pending item reaches a node, for path rebuilding
        reach: dict[int, dict[str, tuple[int, int | None]]] = {nid: {u: (0, None)} for u, nid in start.items()}
        info: dict[int, dict] = {}
        frontier = {u: {nid} for u, nid in start.items()}
        for depth in range(1, radius + 1):
            ids = sorted({n for f in frontier.values() for n in f})
            if not ids:
                break
            rows = self.run(LOOP_NEIGHBOURS, {"ids": ids, "hub": THREAD_HUB_DEGREE})
            nbrs: dict[int, list[int]] = {}
            for r in rows:
                nbrs.setdefault(r["x"], []).append(r["id"])
                info[r["id"]] = {"kind": r["kind"], "key": r["key"], "title": r["title"]}
            nxt: dict[str, set[int]] = {}
            for u, f in frontier.items():
                for n in f:
                    for m in nbrs.get(n, []):
                        if u not in reach.setdefault(m, {}):
                            reach[m][u] = (depth, n)
                            nxt.setdefault(u, set()).add(m)
            frontier = nxt

        def chain(u: str, node: int) -> list[int]:
            out = []
            while node is not None:
                out.append(node)
                node = reach[node][u][1]
            return out            # node ... start(u)

        best: dict[tuple[str, str], tuple[int, int]] = {}
        for node, who in reach.items():
            us = sorted(who)
            for i, a in enumerate(us):
                for b in us[i + 1:]:
                    d = who[a][0] + who[b][0]
                    if d <= hops and (d < best.get((a, b), (99, 0))[0]):
                        best[(a, b)] = (d, node)
        rows = []
        for (a, b), (d, node) in best.items():
            path = list(reversed(chain(a, node))) + chain(b, node)[1:]       # start(a) ... node ... start(b)
            via = [info[n] for n in path[1:-1] if n in info]
            rows.append({"a": a, "b": b, "hops": d, "via": via})

        parent = {u: u for u in urls}

        def find(u: str) -> str:
            while parent[u] != u:
                parent[u] = parent[parent[u]]
                u = parent[u]
            return u

        for r in rows:
            parent[find(r["a"])] = find(r["b"])
        groups: dict[str, list[str]] = {}
        for u in urls:
            groups.setdefault(find(u), []).append(u)
        by_url = {x["url"]: x for x in items}
        threads, alone = [], []
        for members in groups.values():
            if len(members) == 1:
                alone.append(by_url[members[0]])
                continue
            mset = set(members)
            links = [r for r in rows if r["a"] in mset]
            # Name the thread after the node its links pass through most often (the shared cause).
            seen: dict[str, list] = {}
            for r in links:
                for n in r["via"]:
                    if n["title"] and n["key"] not in mset:
                        seen.setdefault(n["key"], [0, n])[0] += 1
            hub = max(seen.values(), key=lambda v: v[0])[1] if seen else None
            name = _clip(hub["title"], 70) if hub else _clip(by_url[members[0]]["title"], 70)
            threads.append({
                "name": name,
                "via": hub,
                "items": [by_url[u] for u in members],
                "links": [{"from": _clip(by_url[r["a"]]["title"], 60), "to": _clip(by_url[r["b"]]["title"], 60),
                           "hops": r["hops"], "through": [_via_label(n) for n in r["via"]],
                           "through_keys": [n["key"] for n in r["via"]]}
                          for r in sorted(links, key=lambda r: r["hops"])],
            })
        threads.sort(key=lambda t: -len(t["items"]))
        return {"pending": len(items), "threads": threads, "standalone": alone,
                "summary": loops.msg("threads_summary", lang, n=len(items), t=len(threads), s=len(alone)),
                "how": f"neighbourhoods of each pending item over NAVIGATED_TO|DOWNLOADED|RESULTED_IN|INCLUDES, "
                       f"paths ≤{hops} hops, never through hub nodes with degree > {THREAD_HUB_DEGREE}"}

    def due_nudges(self, now: float | None = None, mark: bool = True, max_items: int = 3,
                   lang: str = "en") -> list[dict]:
        """
        What to notify right now. Reminders the user asked for always go out. Rule-based tab nudges are capped
        at loops.DAILY_TAB_NUDGES per day; past that, a single daily digest ("12 things pending") instead.
        Marks what it returns as sent, so nothing repeats on the next poll.
        """
        now = int(time.time() if now is None else now)
        lang = loops.lang_of(lang)
        if mark:
            self._archive_stale(now)
        out: list[dict] = []
        for r in self.run(LIST_REMINDERS, {"statuses": ["pending"]}):
            if (r["due_at"] or 0) <= now:
                out.append({"id": f"rem:{r['id']}", "title": loops.msg("reminder_title", lang), "message": r["text"],
                            "url": r["location"] if (r["location"] or "").startswith("http") else None})
        reminded = {x["url"] for x in out if x["url"]}
        due = [t for t in self.run(LIST_TABS, {"statuses": ["open", "parked"]})
               if loops.is_due(t, now) and t["url"] not in reminded and not loops.is_tab_noise(t)]
        due.sort(key=lambda t: (-loops.priority(t), loops.idle_since(t)))

        midnight = int(datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        sent_today = self.run(TABS_NUDGED_SINCE, {"since": midnight})[0]["n"]
        room = max(0, min(max_items - len(out), loops.DAILY_TAB_NUDGES - sent_today))
        tabs, rest = due[:room], due[room:]
        ctx = self._loop_context([t["url"] for t in tabs])
        for t in tabs:
            t["context"] = ctx.get(t["url"], {})
            emoji = loops.KINDS.get(t["kind"] or "other", loops.KINDS["other"])[1]
            out.append({"id": f"tab:{t['url']}", "title": loops.msg("tab_title", lang, emoji=emoji),
                        "message": loops.nudge_text(t, now, lang), "url": t["url"]})

        today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        digest_day = (self.run(GET_META, {"key": "digest_day"}) or [{"value": None}])[0]["value"]
        send_digest = bool(rest) and not tabs and digest_day != today and len(out) < max_items
        if send_digest:
            out.append({"id": f"digest:{today}", "title": loops.msg("digest_title", lang, n=len(due)),
                        "message": loops.msg("digest", lang, summary=loops.digest_summary([t["kind"] for t in due], lang)),
                        "url": None})
        out = out[:max_items]
        if mark and out:
            with self.transaction():
                rids = [x["id"][4:] for x in out if x["id"].startswith("rem:")]
                urls = [x["id"][4:] for x in out if x["id"].startswith("tab:")]
                if rids:
                    self.run(REMINDERS_NUDGED, {"ids": rids, "now": now})
                if urls:
                    self.run(TABS_NUDGED, {"urls": urls, "now": now})
                if send_digest:
                    self.run(SET_META, {"key": "digest_day", "value": today})
        return out


# --------------------------------------------------------------------------- #
# Connection factory
# --------------------------------------------------------------------------- #

def _connect(db_path: Path, read_only: bool, wait: float = LOCK_WAIT_SECONDS) -> "relate.Connection":
    """relate.connect() with retry-on-lock (Relate raises OperationalError 'storage locked')."""
    deadline = time.monotonic() + wait
    delay = 0.05
    while True:
        try:
            return relate.connect(str(db_path), read_only=read_only)
        except relate.RelateError as exc:
            if "locked" not in str(exc).lower():
                raise
            if time.monotonic() >= deadline:
                who = "a sync is probably running" if read_only else "another process is reading or syncing"
                raise GraphLockedError(f"{db_path} is locked ({who}). Try again in a few seconds.") from exc
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


@contextmanager
def open_graph(path: str | os.PathLike | None = None, *, read_only: bool = False) -> Iterator[Graph]:
    """
    Open the BrowserGraph database.

    * writer (default): creates the file if needed and bootstraps the schema. Exclusive.
    * read_only=True: used by the MCP server and `ask`. Many readers may coexist; the server
      opens a fresh connection per tool call, so it always sees the latest sync and never
      keeps a connection across threads (Relate connections are thread-affine).
    """
    db_path = resolve_db_path(path)
    if read_only:
        if not db_path.exists():
            raise GraphNotFoundError(
                f"No graph at {db_path}. Run `python cli.py sync` first (or set BROWSERGRAPH_DB)."
            )
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = _connect(db_path, read_only)
    try:
        graph = Graph(conn)
        if not read_only:
            graph.ensure_schema()
        yield graph
    finally:
        conn.close()
