"""
sync.py - read Chrome/Brave (Chromium) history and load it into the Relate graph.

Flow per browser profile:
    1. copy the `History` SQLite file (+ WAL/SHM) to a temp dir  -> no locks, browser can stay open
    2. read `urls` + `visits` (+ `from_visit`, resolved inside SQL) and `downloads`
    3. upsert Pages / NAVIGATED_TO edges / Searches / Files / DOWNLOADED edges in ONE transaction,
       together with the incremental watermark, so a crash never leaves a half-synced graph.

Everything is local: the temp copy lives in a TemporaryDirectory that is deleted on exit.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import parse_qs, urlparse

from privacy import is_blocked_url, load_policy, redact_url
from urlkey import shorten_url

from db import open_graph

# --------------------------------------------------------------------------- #
# Chromium constants
# --------------------------------------------------------------------------- #

# Chromium stores times as microseconds since 1601-01-01 UTC.
_CHROME_EPOCH_OFFSET = 11_644_473_600
# visits.transition: low 8 bits = core type, high bits = qualifiers.
_CORE_MASK = 0xFF
_TRANSITIONS = {
    0: "link", 1: "typed", 2: "auto_bookmark", 3: "auto_subframe", 4: "manual_subframe",
    5: "generated", 6: "auto_toplevel", 7: "form_submit", 8: "reload",
    9: "keyword", 10: "keyword_generated",
}
_SUBFRAME = {3, 4}                 # iframes: not something the user "navigated" to
_REDIRECT_MASK = 0xC0000000        # client | server redirect qualifiers
_DOWNLOAD_COMPLETE = 1             # downloads.state

VISIT_CHUNK = 20_000
def safe_url(url: str) -> str:
    """Redact secret params and cap the byte length (urlkey.shorten_url) so Relate's `page_url` index accepts it."""
    return shorten_url(url)


# --------------------------------------------------------------------------- #
# Locating browser profiles
# --------------------------------------------------------------------------- #

def _roots() -> dict[str, Path]:
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
        return {
            "chrome": base / "Google" / "Chrome",
            "brave": base / "BraveSoftware" / "Brave-Browser",
            "chromium": base / "Chromium",
            "edge": base / "Microsoft Edge",
        }
    if sys.platform.startswith("win"):
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        return {
            "chrome": local / "Google" / "Chrome" / "User Data",
            "brave": local / "BraveSoftware" / "Brave-Browser" / "User Data",
            "chromium": local / "Chromium" / "User Data",
            "edge": local / "Microsoft" / "Edge" / "User Data",
        }
    cfg = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    return {
        "chrome": cfg / "google-chrome",
        "brave": cfg / "BraveSoftware" / "Brave-Browser",
        "chromium": cfg / "chromium",
        "edge": cfg / "microsoft-edge",
    }


@dataclass(frozen=True)
class Source:
    browser: str      # chrome | brave | ...
    profile: str      # Default, "Profile 1", ...
    history: Path     # path to the live History file
    label: str = ""   # human profile name from Chromium Local State (never an email)

    @property
    def key(self) -> str:
        """Stable id used for the sync watermark and to namespace visit ids."""
        return f"{self.browser}:{self.profile}"


def read_profile_labels(root: Path) -> dict[str, str]:
    """Read human profile names (e.g. 'Work', 'Personal') from Chromium's `Local State` file.

    Never returns email addresses (privacy); if two profiles share a display name, disambiguates
    with the folder name (e.g. 'Alex (Profile 4)').
    """
    state = root / "Local State"
    if not state.is_file():
        return {}
    try:
        data = json.loads(state.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, json.JSONDecodeError):
        return {}
    cache = (data.get("profile") or {}).get("info_cache") or {}
    if not isinstance(cache, dict):
        return {}
    raw: dict[str, str] = {}
    for prof, info in cache.items():
        if not isinstance(info, dict):
            continue
        name = str(info.get("name") or info.get("shortcut_name") or info.get("gaia_given_name") or "").strip()
        if name and "@" not in name:
            raw[prof] = name
    counts: dict[str, int] = {}
    for name in raw.values():
        counts[name.lower()] = counts.get(name.lower(), 0) + 1
    return {
        prof: f"{name} ({prof})" if counts.get(name.lower(), 0) > 1 else name
        for prof, name in raw.items()
    }


def discover_sources(browsers: list[str] | None = None, profile: str | None = None) -> list[Source]:
    """Find History files for the requested browsers (default: every one installed)."""
    found: list[Source] = []
    for browser, root in _roots().items():
        if browsers and browser not in browsers:
            continue
        if not root.is_dir():
            continue
        labels = read_profile_labels(root)
        profiles = [profile] if profile else ["Default", *sorted(p.name for p in root.glob("Profile *"))]
        for prof in profiles:
            hist = root / prof / "History"
            if hist.is_file():
                found.append(Source(browser, prof, hist, labels.get(prof, "")))
    return found


# --------------------------------------------------------------------------- #
# Reading the SQLite history
# --------------------------------------------------------------------------- #

@contextmanager
def snapshot(history: Path) -> Iterator[sqlite3.Connection]:
    """
    Copy History (+ -wal/-shm if present) to a temp dir and open the copy.
    The browser keeps an exclusive lock on the original while running; the copy is ours.
    """
    with tempfile.TemporaryDirectory(prefix="browsergraph_") as tmp:
        dst = Path(tmp) / "History"
        try:
            shutil.copy2(history, dst)
        except PermissionError as exc:  # mostly Windows with the browser open
            raise RuntimeError(
                f"Cannot read {history} ({exc}). Close the browser once and retry, "
                "or pass --history-path to a copy of the file."
            ) from exc
        for suffix in ("-wal", "-shm"):
            side = history.with_name(history.name + suffix)
            if side.exists():
                shutil.copy2(side, dst.with_name(dst.name + suffix))
        conn = sqlite3.connect(dst)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


def chrome_to_unix(value: int | None) -> int | None:
    """Chromium microsecond timestamp (1601 epoch) -> Unix seconds. 0/None -> None."""
    if not value:
        return None
    return value // 1_000_000 - _CHROME_EPOCH_OFFSET


def transition_name(raw: int) -> str:
    name = _TRANSITIONS.get(raw & _CORE_MASK, "other")
    return f"{name}+redirect" if raw & _REDIRECT_MASK else name


def is_web_url(url: str | None) -> bool:
    return bool(url) and url.startswith(("http://", "https://"))


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


# Search engines whose result-page URL carries the query. Used as a fallback for
# `keyword_search_terms`, which only records searches made through the omnibox.
_SEARCH_ENGINES: tuple[tuple[str, str, str], ...] = (
    # (host contains, path prefix, query parameter)
    ("google.", "/search", "q"),
    ("bing.com", "/search", "q"),
    ("duckduckgo.com", "/", "q"),
    ("search.brave.com", "/search", "q"),
    ("search.yahoo.com", "/search", "p"),
    ("ecosia.org", "/search", "q"),
    ("startpage.com", "/", "query"),
)


def normalize_term(term: str) -> str:
    return " ".join(term.lower().split())[:500]


def search_term_of(url: str) -> str | None:
    """'https://www.google.com/search?q=hnsw+index' -> 'hnsw index' (None if not a search page)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    for needle, path, param in _SEARCH_ENGINES:
        if needle in host and parsed.path.startswith(path):
            values = parse_qs(parsed.query).get(param)
            if values and values[0].strip():
                return normalize_term(values[0])
    return None


# `from_visit` is resolved in SQL, so every row is self-contained and an incremental
# sync (id > watermark) can still link a new visit to an old one.
_VISITS_SQL = """
SELECT v.id            AS visit_id,
       v.visit_time    AS visit_time,
       v.transition    AS transition,
       u.url           AS url,
       u.title         AS title,
       u.last_visit_time AS last_visit_time,
       fu.url          AS from_url,
       fu.title        AS from_title,
       fu.last_visit_time AS from_last_visit_time
FROM visits v
JOIN urls u            ON u.id  = v.url
LEFT JOIN visits fv    ON fv.id = v.from_visit
LEFT JOIN urls fu      ON fu.id = fv.url
WHERE v.id > ?
ORDER BY v.id
"""


def history_fingerprint(history: Path) -> str:
    """
    Stable id for a History file given with --history-path: derived from its first visit, so the
    same history keeps its key when moved or copied (no duplicate edges), while two different
    histories never share a watermark.
    """
    with snapshot(history) as conn:
        row = conn.execute("SELECT id, visit_time FROM visits ORDER BY id LIMIT 1").fetchone()
    seed = f"{row['id']}:{row['visit_time']}" if row else "empty"
    return "file-" + hashlib.sha1(seed.encode()).hexdigest()[:10]


def iter_visit_chunks(conn: sqlite3.Connection, after_id: int) -> Iterator[list[sqlite3.Row]]:
    cur = conn.execute(_VISITS_SQL, (after_id,))
    while True:
        rows = cur.fetchmany(VISIT_CHUNK)
        if not rows:
            return
        yield rows


def _download_columns(conn: sqlite3.Connection) -> set[str]:
    return {r["name"] for r in conn.execute("PRAGMA table_info(downloads)")}


def read_search_terms(conn: sqlite3.Connection, since_visit_id: int = 0) -> list[sqlite3.Row]:
    """Omnibox searches: Chromium links each term to the URL of its results page.
    Incremental: only terms whose results page was visited after the watermark (a full profile has
    thousands of terms; re-merging all of them on every sync made a no-op sync take seconds)."""
    where = "WHERE u.id IN (SELECT url FROM visits WHERE id > ?)" if since_visit_id else ""
    try:
        return conn.execute(f"""
            SELECT k.term AS term, u.url AS url, u.title AS title, u.last_visit_time AS last_visit_time
            FROM keyword_search_terms k JOIN urls u ON u.id = k.url_id {where}
        """, (since_visit_id,) if since_visit_id else ()).fetchall()
    except sqlite3.OperationalError:  # table missing (very old or stripped profiles)
        return []


def read_downloads(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Completed downloads. Optional columns vary by Chromium version, so we probe them."""
    cols = _download_columns(conn)
    if not cols:
        return []

    def col(name: str) -> str:
        return f"d.{name} AS {name}" if name in cols else f"NULL AS {name}"

    chain = (
        "(SELECT c.url FROM downloads_url_chains c WHERE c.id = d.id "
        "ORDER BY c.chain_index DESC LIMIT 1) AS final_url"
    )
    sql = f"""
        SELECT d.id AS id, {col('guid')}, {col('target_path')}, {col('current_path')},
               {col('start_time')}, {col('end_time')}, {col('mime_type')},
               {col('tab_url')}, {col('tab_referrer_url')}, {col('referrer')},
               {col('state')}, {chain}
        FROM downloads d
        ORDER BY d.id
    """
    try:
        rows = conn.execute(sql).fetchall()
    except sqlite3.OperationalError:  # downloads_url_chains missing in very old profiles
        rows = conn.execute(sql.replace(chain, "NULL AS final_url")).fetchall()
    return [r for r in rows if r["state"] in (None, _DOWNLOAD_COMPLETE)]


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #

@dataclass
class SyncReport:
    source: str
    pages: int = 0
    navigations: int = 0
    searches: int = 0
    files: int = 0
    new_files: int = 0
    downloads: int = 0
    last_visit_id: int = 0


def sync_source(src: Source, graph, *, full: bool = False, log: Callable[[str], None] = print) -> SyncReport:
    """Load ONE browser profile into an already-open writable graph."""
    rep = SyncReport(source=src.key)
    policy = load_policy()
    # v0.3 also stores visits that start a chain (OPENED); re-read each profile once to backfill them.
    opens_key = f"{src.key}#opened"
    backfill = not full and graph.get_last_visit_id(opens_key) == 0
    watermark = 0 if (full or backfill) else graph.get_last_visit_id(src.key)
    rep.last_visit_id = watermark

    with snapshot(src.history) as conn, graph.transaction():
        files_before = graph.count_files()
        searches: dict[tuple[str, str], dict] = {}

        def add_search(term: str, url: str, ts: int | None) -> None:
            key = (term, url)
            if key not in searches or (ts or 0) > searches[key]["ts"]:
                searches[key] = {"term": term, "url": url, "ts": ts or 0}

        # ---- pages + navigation edges -------------------------------------
        for chunk in iter_visit_chunks(conn, watermark):
            pages: dict[str, dict] = {}
            navs: list[dict] = []
            opens: list[dict] = []

            def add_page(url: str, title: str | None, last_visit: int | None) -> None:
                prev = pages.get(url)
                lv = last_visit or 0
                if prev is None:
                    pages[url] = {"url": url, "title": title or "", "domain": domain_of(url), "last_visit": lv}
                else:
                    if lv > prev["last_visit"]:
                        prev["last_visit"] = lv
                    if title and not prev["title"]:
                        prev["title"] = title

            for r in chunk:
                rep.last_visit_id = max(rep.last_visit_id, r["visit_id"])
                if (r["transition"] & _CORE_MASK) in _SUBFRAME or not is_web_url(r["url"]):
                    continue
                if is_blocked_url(r["url"], policy):
                    continue
                url = safe_url(r["url"])              # no tokens / signed links / oversized URLs
                add_page(url, r["title"], chrome_to_unix(r["last_visit_time"]))
                term = search_term_of(r["url"])
                if term:
                    add_search(term, url, chrome_to_unix(r["visit_time"]))
                raw_from = r["from_url"]
                from_url = (
                    safe_url(raw_from)
                    if is_web_url(raw_from) and not is_blocked_url(raw_from, policy)
                    else ""
                )
                if from_url and from_url != url:
                    add_page(from_url, r["from_title"], chrome_to_unix(r["from_last_visit_time"]))
                    navs.append({
                        "src": from_url, "dst": url,
                        "visit_id": f"{src.key}:{r['visit_id']}",
                        "profile": src.key, "title": r["title"] or "",
                        "timestamp": chrome_to_unix(r["visit_time"]),
                        "transition": transition_name(r["transition"]),
                    })
                elif not from_url:                    # new tab, typed URL, bookmark, link from another app
                    opens.append({
                        "url": url, "visit_id": f"{src.key}:{r['visit_id']}", "profile": src.key,
                        "title": r["title"] or "",
                        "timestamp": chrome_to_unix(r["visit_time"]),
                        "transition": transition_name(r["transition"]),
                    })
            graph.upsert_pages(pages.values())
            graph.upsert_navigations(navs)
            graph.upsert_opens(opens)
            rep.pages += len(pages)
            rep.navigations += len(navs)

        # ---- searches (omnibox table + search-engine URLs) -----------------------
        # Only terms whose results page got a new visit since the watermark (all of them on the first sync).
        search_pages: dict[str, dict] = {}
        for k in read_search_terms(conn, watermark):
            if not is_web_url(k["url"]) or not (k["term"] or "").strip() or is_blocked_url(k["url"], policy):
                continue
            lv = chrome_to_unix(k["last_visit_time"])
            url = safe_url(k["url"])
            search_pages[url] = {"url": url, "title": k["title"] or "",
                                 "domain": domain_of(url), "last_visit": lv or 0}
            add_search(normalize_term(k["term"]), url, lv)
        graph.upsert_pages(search_pages.values())   # results page may predate the watermark
        graph.upsert_searches(searches.values())
        rep.searches = len(searches)

        # ---- downloads -------------------------------------------------------
        files, dls, page_rows = [], [], {}
        for d in read_downloads(conn):
            path = d["target_path"] or d["current_path"] or ""
            if not path:
                continue
            origin_raw = next((u for u in (d["tab_url"], d["referrer"], d["tab_referrer_url"]) if is_web_url(u)), None)
            if is_blocked_url(origin_raw, policy) or is_blocked_url(d["final_url"], policy):
                continue
            uid = f"{src.key}:{d['guid'] or d['id']}"
            started = chrome_to_unix(d["start_time"])
            files.append({
                "uid": uid,
                "filename": Path(path.replace("\\", "/")).name,
                "path": path,
                "mime_type": d["mime_type"] or "",
                "downloaded_at": chrome_to_unix(d["end_time"]) or started,
                "source_url": safe_url(d["final_url"]) if d["final_url"] else "",
            })
            # The page the download was started from: tab URL, else HTTP referrer, else tab referrer.
            origin = safe_url(origin_raw) if origin_raw else None
            if origin:
                page_rows.setdefault(origin, {"url": origin, "title": "", "domain": domain_of(origin),
                                              "last_visit": started or 0})
                dls.append({"page_url": origin, "uid": uid, "profile": src.key, "timestamp": started})
        graph.upsert_pages(page_rows.values())   # no-op for pages already known; creates missing ones
        graph.upsert_files(files)
        graph.upsert_downloads(dls)
        rep.files, rep.downloads = len(files), len(dls)
        rep.new_files = graph.count_files() - files_before

        # Watermark commits in the same transaction as the data it describes.
        graph.set_last_visit_id(src.key, rep.last_visit_id, int(time.time()), label=src.label)
        if backfill or full:
            graph.set_last_visit_id(opens_key, 1, int(time.time()), label="")

    tag = f"{src.key} [{src.label}]" if src.label else src.key
    log(f"  {tag}: {rep.pages} pages and {rep.navigations} navigations read since visit "
        f"{watermark}, {rep.searches} searches, {rep.new_files} new files "
        f"({rep.files} downloads in profile) -> watermark {rep.last_visit_id}")
    return rep


def sync(
    db_path: str | os.PathLike | None = None,
    *,
    browsers: list[str] | None = None,
    profile: str | None = None,
    history_path: str | os.PathLike | None = None,
    full: bool = False,
    log: Callable[[str], None] = print,
) -> list[SyncReport]:
    """Public entry point used by the CLI."""
    if history_path:
        hist = Path(history_path).expanduser().resolve()
        if not hist.is_file():
            raise FileNotFoundError(f"History file not found: {history_path}")
        # The watermark key must be unique per history: two different History files share
        # visit ids, so a shared key would make the second sync silently skip everything.
        sources = [Source("custom", history_fingerprint(hist), hist)]
    else:
        sources = discover_sources(browsers, profile)
    if not sources:
        raise FileNotFoundError(
            "No Chrome/Brave history found. Use --history-path /path/to/History, or --browser."
        )

    reports: list[SyncReport] = []
    with open_graph(db_path) as graph:
        log(f"Syncing {len(sources)} profile(s)...")
        for src in sources:
            reports.append(sync_source(src, graph, full=full, log=log))
        graph.backfill_profiles()
        stats = graph.stats()
    log("Graph now holds: " + ", ".join(f"{v} {k}" for k, v in stats.items()))
    return reports
