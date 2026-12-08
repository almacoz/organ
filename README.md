# Organ

**Your browsing history as a local graph your AI agent can reason over and remember in.**

> *"Where did I download that invoice from?"* · *"What did I search before I found that fix?"* ·
> *"What was I doing yesterday afternoon?"* · *"How is this paper related to that repo?"*

Organ turns Chrome / Brave / Edge history into a property graph stored in a single file with
[**Relate by Neo4j**](https://relatedb.ai) (an embedded, open-source graph database queried with Cypher)
and exposes it to Claude Desktop, Claude Code, Cursor or any other agent through
[MCP](https://modelcontextprotocol.io): 11 tools, 3 prompts and a schema resource.

Built for the **Relate by Neo4j Hackathon** — theme *"Context, connected"*.

- 🔒 **100% local & private** – no server, no account, no network calls. Your history never leaves the machine.
- 🕸️ **Connected, not just stored** – the answer to most "where did this come from?" questions lives in the **links between** rows: search → page → page → download.
- 🧠 **Agents can remember** – a separate memory layer (notes, tags, projects) lets the agent save what it learned *on top of* the graph, and that memory comes back in later answers. Your history itself stays read-only.
- 🪶 **Light** – one `.rl` file, two dependencies.

---

## Use case (why a graph?)

Browsers already record *which visit opened which* (`visits.from_visit`), *which page started each download*
and *which search produced which results page*. In SQL, "how did I end up on that download page?" is a
recursive self-join you'd have to write and tune by hand. As a graph it's one pattern:

```cypher
(:Search)-[:RESULTED_IN]->(:Page)-[:NAVIGATED_TO]->(:Page)-[:NAVIGATED_TO]->(:Page)-[:DOWNLOADED]->(:File)
```

An agent gets the *story* (search → article → docs → release page → file), not a pile of URLs — it can find a
downloaded file by searching for a page you visited three hops earlier, find the shortest chain between two
things you saw days apart, and save notes that later show up next to the right file.

## What an agent does with it

Tool calls recorded from the MCP server running on [`demo/demo.rl`](demo/demo.rl) (results trimmed):

```text
User: I fixed a "database is locked" error a few days ago. What did I search and where did it lead?

→ find_searches(keyword="database locked")
  🔍 "sqlite database is locked python" → Google results → Python SQLite: database is locked - Stack Overflow
     → sqlite3 — DB-API 2.0 interface → Write-Ahead Logging
  🔍 "sqlite database is locked python" → … → Stack Overflow → aiosqlite · PyPI → Download files
  ⬇ aiosqlite-0.21.0-py3-none-any.whl

User: Right, the fix was enabling WAL. Remember that.

→ annotate(target="https://stackoverflow.com/questions/2740806/python-sqlite-database-is-locked",
           note="Fix was enabling WAL", tags=["sqlite"])
  saved: note_id b4a3…, tags ["sqlite"]

(next conversation)
User: What was I reading about database locks?

→ trace_research_session(keyword="database is locked")
  ← 🔍 "sqlite database is locked python" → Google results → «Stack Overflow question»
  → «Stack Overflow question» → sqlite3 docs → Write-Ahead Logging
  agent_memory: notes ["Fix was enabling WAL"], tags ["sqlite"]
```

```text
User: What was I doing yesterday?

→ what_was_i_doing(start="yesterday", end="today")
  1 session, 6.6 min, google.com / relatedb.ai / github.com
  🔍 "relate cypher shortestpath"
  Google results → Cypher support - Relate docs → shortestPath with relationship filters · Issue #212 → Stack Overflow

User: How is the Inkpath app I installed related to Relate?

→ find_connection(a="Inkpath-0.9.0", b="Relate - embedded graph database")
  5 hops, spanning 48 h (across sessions):
  📄 Inkpath-0.9.0-arm64.dmg ← Release v0.9.0 ← inkpath/inkpath ← Why we moved our notes app to an embedded graph
     → Meet Relate by Neo4j → Relate - embedded graph database
```

## How it uses Relate

- **Mode:** `single-file` (`.rl`)
- **Why this mode?** Browsing history is personal, local, and queried intermittently by a CLI or MCP agent. A single `.rl` file needs no running server, persists across restarts, is trivial to back up or delete, and supports concurrent read-only agent queries while keeping writes transactional.
- **Cypher features used:** `MERGE`-based idempotent upserts in `UNWIND` batches inside one transaction, uniqueness constraints, variable-length paths with a per-hop time predicate (`ALL(i IN range(...))`), `shortestPath` across three relationship types in either direction, list comprehensions over `nodes(path)` / `relationships(path)`, pattern predicates (`NOT (p)-[:INCLUDES]->(y)`), and Relate's **read-only connections** as the security boundary for agent-written Cypher.

## Graph model

```text
History layer — written only by `sync`, read-only for agents
  (:Page   {url, title, domain, last_visit})
  (:File   {uid, filename, path, mime_type, downloaded_at, source_url})
  (:Search {term, last_used})
  (:Page)-[:NAVIGATED_TO {visit_id, timestamp, transition}]->(:Page)
  (:Page)-[:DOWNLOADED   {timestamp}]->(:File)
  (:Search)-[:RESULTED_IN]->(:Page)                       -- the results page of that query
  (:SyncState {source, last_visit_id})                     -- incremental sync watermark

Agent memory layer — written only by annotate / forget_annotation
  (:Note {id, text, created_at})-[:ABOUT]->(:Page|:File)
  (:Page|:File)-[:TAGGED]->(:Tag {name})
  (:Project {name, description, created_at})-[:INCLUDES {added_at}]->(:Page|:File)
```

`visit_id`, `uid` and `source_url` make every write an idempotent `MERGE` (re-running `sync` never duplicates
anything) and keep one edge **per real visit**. Timestamps are Unix seconds (UTC), converted to ISO-8601 only
in results. Searches come from Chromium's `keyword_search_terms` table plus the query string of Google / Bing /
DuckDuckGo / Brave / Yahoo / Ecosia / Startpage result URLs.

### The "session" predicate (why results are trustworthy)

A browser stores one edge per visit, so a popular link (`docs → releases`) can exist hundreds of times across
months. A naive variable-length path would glue unrelated days together. Every multi-hop query therefore only
follows a chain when each hop happens **at or after the previous one and within 30 minutes of it**
(`SESSION_GAP_SECONDS` in `db.py`). In the demo data, the same `relatedb.ai → docs` link was also clicked 40 days
earlier; it is correctly *not* part of the recent trail (and a test checks it). `find_connection` is the one
deliberate exception: it looks for links *across* sessions and reports whether the chain is `single_session`.

```cypher
-- find_file_origin (from db.py)
MATCH (f:File)
WHERE toLower(f.filename) CONTAINS $needle OR toLower(f.path) CONTAINS $needle
WITH f ORDER BY f.downloaded_at DESC LIMIT $file_limit
OPTIONAL MATCH (src:Page)-[dl:DOWNLOADED]->(f)
OPTIONAL MATCH path = (a:Page)-[rs:NAVIGATED_TO*1..3]->(src)
WHERE ALL(i IN range(0, size(rs) - 2)
          WHERE rs[i].timestamp <= rs[i + 1].timestamp
            AND rs[i + 1].timestamp - rs[i].timestamp <= $gap)
  AND last(rs).timestamp <= dl.timestamp + $slack
  AND dl.timestamp - last(rs).timestamp <= $gap
RETURN f.filename, src.url, [n IN nodes(path) | n.title] AS trail
```

---

## Quick start

Requires **Python 3.10+** (tested on 3.10 and 3.12; `relate-db` 1.5–1.6; wheels for Linux x86-64/arm64, macOS, Windows x86-64).

```bash
git clone https://github.com/almacoz/organ && cd organ
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# One command: rebuild the fake-history demo and open the viewer with a replayed agent session
python cli.py demo                                               # then: 🤖 Agente tab → ▶ Reproducir

# Or query the pre-built demo store directly (touches nothing of yours):
python cli.py --db demo/demo.rl ask invoice                      # where did this file come from?
python cli.py --db demo/demo.rl ask neo4j                        # finds a file via its session trail
python cli.py --db demo/demo.rl ask "sqlite locked" --mode search
python cli.py --db demo/demo.rl timeline --start 7d
python cli.py --db demo/demo.rl connect "Inkpath-0.9.0" "Relate - embedded graph database"
python cli.py --db demo/demo.rl cypher "MATCH (s:Search) RETURN s.term"
python cli.py --db demo/demo.rl view --out /tmp/demo.html        # interactive offline graph viewer

# Then on your real browsers (Chrome, Brave, Chromium, Edge; every profile found):
python cli.py sync
python cli.py ask "invoice"
```

Default database: `~/.browsergraph/browsergraph.rl`. Override with `--db PATH` or `BROWSERGRAPH_DB`.

### CLI

| Command | What it does |
|---|---|
| `sync [--browser chrome\|brave\|chromium\|edge\|all] [--profile "Profile 1"] [--history-path FILE] [--full]` | Copy the History file to a temp dir and load it. Incremental after the first run. Safe with the browser open. |
| `ask "<text>" [--mode auto\|file\|topic\|search\|domains] [--limit N] [--json]` | `auto`: file name → files whose session trail matches → topic search. `search`: what you searched and where it led. `--json` prints exactly what the MCP tools return. |
| `timeline [--start 24h] [--end now]` | Sessions in a time window with searches and downloads. Accepts ISO dates, `today`, `yesterday`, `24h`, `7d`. |
| `connect A B [--max-hops 6]` | Shortest chain of navigations / downloads / searches between two things. |
| `cypher "<query>" [--params JSON]` | Read-only Cypher. |
| `note TARGET [--text …] [--tag …] [--project …]` / `recall [words] [--tag] [--project]` | Write to / read from the agent memory layer by hand. |
| `view [--query TOPIC] [--out FILE] [--max-stories 60] [--agent-trace FILE] [--no-open]` | Export the zero-CDN interactive viewer (one story per browsing session). `--agent-trace` adds a replay of a recorded agent session. |
| `demo [--no-open]` | Rebuild `demo/demo_History`, `demo/demo.rl` and `demo/index.html` (viewer + scripted agent replay). See [`demo/README.md`](demo/README.md). |
| `mcp [--read-only] [--trace FILE]` | Start the MCP server on stdio. `--read-only` hides the two memory-writing tools; `--trace` appends every tool call and result to a local JSONL file for `view --agent-trace`. |

---

## Connect your agent (MCP)

Use absolute paths. Run `python cli.py sync` at least once first (or point `--db` at `demo/demo.rl`).

**Claude Code**
```bash
claude mcp add organ -- /abs/path/.venv/bin/python /abs/path/organ/cli.py mcp
```

**Claude Desktop** — `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, Windows: `%APPDATA%\Claude\`):
```json
{
  "mcpServers": {
    "organ": {
      "command": "/abs/path/.venv/bin/python",
      "args": ["/abs/path/organ/cli.py", "mcp"]
    }
  }
}
```

**Cursor** — same JSON in `~/.cursor/mcp.json`. Add `"--db", "/path/to/file.rl"` before `"mcp"` for a non-default
database, and `"--read-only"` after it to disable the memory tools.

### Tools

| Tool | Question it answers |
|---|---|
| `find_file_origin(filename_query)` | *Where did this download come from?* Walks up to 3 session-bounded hops back from the download page, shows the search that started the trail, and any saved `agent_memory`. Falls back to graph-context search when no file name matches. |
| `trace_research_session(keyword)` | *What was I reading around this topic?* Path before (`came_from`), path after (`led_to`), downloads, searches, memory. |
| `find_searches(keyword)` | *What did I search for X, and where did it lead?* Results page → next 3 hops → files downloaded. |
| `what_was_i_doing(start, end)` | *What was I doing yesterday / this morning?* Sessions with duration, top domains, searches, downloads, a one-line path. |
| `find_connection(a, b)` | *How are A and B related?* `shortestPath` over navigations, downloads and searches, either direction, across sessions; returns alternatives for each end. |
| `get_top_connected_domains()` | *Which sites are my bridges?* `direct_downloads`, `gateway_downloads`, `bridge_paths`. |
| `get_graph_schema()` | Labels, properties, relationship counts, conventions and example queries. |
| `run_cypher(query, params_json)` | Anything else, read-only (max 500 rows). |
| `recall(query, tag, project)` | What the agent saved, plus `suggested_additions`: items the graph links to a project that aren't in it yet. |
| `annotate(target, note, tags, project)` ✍️ | Save a note / tags / project membership about a page or file. |
| `forget_annotation(...)` ✍️ | Remove a note, tag or project. Never touches history. |

**Prompts:** `reconstruct_research(topic)`, `where_did_this_come_from(filename)`, `daily_review(day)`.
**Resource:** `browsergraph://schema`.

### Safety model

- Every read tool, **including `run_cypher`**, opens a Relate connection with `read_only=True`; Relate itself rejects
  writes on it (`WriteOnReadOnlyAccessDatabase`). A clause filter rejects `CREATE/MERGE/SET/DELETE/…` before the
  query is even sent, ignoring keywords inside strings and comments.
- The two ✍️ tools only `CREATE`/`MERGE`/`DELETE` nodes labelled `Note`, `Tag`, `Project` and their edges; labels
  and keys are interpolated only from a whitelist. A test checks that pages, files, navigations, downloads and
  searches are unchanged after annotating and forgetting.
- `--read-only` removes the ✍️ tools from the server entirely.

---

## The viewer

`python cli.py view` writes one self-contained HTML file (no CDN, no network) — `python cli.py demo` shows it on fake data.

- **One story = one browsing session** (the same 30-minute rule the tools use). A page you visit every day, like your
  inbox, appears in each session instead of gluing unrelated days into one blob. Long sessions are trimmed to 30 cards,
  keeping the pages that lead to downloads or start from a search, and wrap into rows instead of one tall column.
- Search-results pages are shown as the query (`🔍 "hnsw index paper"`).
- **🤖 Agente tab**: step through an agent session — each step shows the question, the tool call and its result,
  and lights up the cards it returned. Works with the scripted demo or with a real session recorded via `mcp --trace`.
- Keyboard: <kbd>F</kbd> centre (the selected card, if any) · <kbd>J</kbd>/<kbd>K</kbd> next/previous story ·
  <kbd>/</kbd> search · <kbd>Esc</kbd> clear selection and filters · <kbd>+</kbd>/<kbd>-</kbd> zoom.

> The export of your **real** history (`browsergraph.html` by default) contains your browsing data. It is git-ignored;
> don't publish it. Publish `demo/index.html` instead.

## How `sync` works

1. Locate `History` for Chrome / Brave / Chromium / Edge profiles (Linux, macOS, Windows).
2. **Copy** it (plus `-wal`/`-shm`) to a temp directory → no lock conflicts with a running browser. The copy is deleted afterwards.
3. Read `urls` ⋈ `visits` with `from_visit` resolved **in SQL**, so an incremental run can still connect a new visit to an old one. Ignored: iframes, non-`http(s)` URLs, self-loops.
4. Read `keyword_search_terms` and search-engine result URLs → `(:Search)-[:RESULTED_IN]->(:Page)`.
5. Read completed `downloads`; the origin page is `tab_url`, else `referrer`, else `tab_referrer_url`.
6. Write everything in **one transaction together with the watermark**, in `UNWIND` batches of 5 000 rows.

The watermark is per browser profile (`chrome:Default`), or, for `--history-path`, per *history* (a fingerprint of its
first visit): two different files never share a watermark, and the same file moved elsewhere doesn't create
duplicate edges.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q          # 26 tests, ~1 s, all on generated fake history
```

They cover session stitching, idempotent re-sync, per-history watermarks, search extraction, every read tool,
write rejection in `run_cypher` (with and without the clause filter), the annotate → recall → forget round trip,
session-based viewer stories, the scripted demo and recorded-trace replay.

## Performance

Synthetic 100 000-visit history (≈94 000 pages, 88 000 navigation edges, 191 downloads), one run on a small Linux
VM — treat as order-of-magnitude: first `sync` ≈ 8 s; `find_file_origin` 0.4 s, `trace_research_session` 0.5 s,
`get_top_connected_domains` 0.4 s, `find_connection` 0.15 s, `what_was_i_doing` (7 days) 0.1 s, `find_searches` < 0.01 s.
Reproduce: `python demo/make_demo_history.py --noise 100000 --out /tmp/big_History`.

## Privacy

Everything runs in-process on your machine. Organ never makes network requests and never modifies your
browser profile; it only reads a temporary copy of the history file. The `.rl` file and any `view` export contain
your browsing history — treat them like the History file itself (`*.rl` and `browsergraph.html` are git-ignored).
Your MCP client *will* see tool results (page titles, URLs, file paths) — that is the point; only connect it to
agents you trust with that information.

## Limitations

- Chromium-family browsers only (Chrome, Brave, Chromium, Edge). Firefox/Safari use different schemas.
- Download → page linkage depends on what the browser recorded; some downloads (`blob:` URLs, extensions, "Save as") have no origin page and are reported as such.
- A navigation edge exists only when the browser recorded `from_visit`; typed URLs, bookmarks and new tabs start a fresh chain.
- Sessions in `what_was_i_doing` are split purely by time (30-minute gaps), so parallel tabs in the same window of time form one session.
- On Windows the browser may hold `History` exclusively; if the copy fails, close the browser once or pass `--history-path` a manual copy.
- `bridge_score = bridge_paths + 5 × (direct + gateway downloads)` is a transparent heuristic, not a statistical model.
- `relate-db` is a young (Neo4j Labs) project; tested against `relate-db` 1.5.0 and 1.6.0.

## Project layout

```text
organ/
├── README.md
├── LICENSE
├── requirements.txt / requirements-dev.txt
├── db.py                      # Relate wrapper: connections, schema, ALL Cypher, every query method
├── sync.py                    # Chrome/Brave History  ->  graph (pages, navigations, searches, downloads)
├── mcp_server.py              # FastMCP server: 11 tools, 3 prompts, 1 resource
├── cli.py                     # sync | ask | timeline | connect | cypher | note | recall | view | demo | mcp
├── viewer.py                  # 100% local interactive HTML viewer (stories = sessions, agent replay tab)
├── agent_trace.py             # tool calls -> replay steps; scripted demo; `mcp --trace` recordings
├── tests/test_browsergraph.py
└── demo/
    ├── README.md              # what's in the demo + 2-minute video script
    ├── make_demo_history.py   # fake Chrome History (with searches) for demos, tests and benchmarks
    ├── demo.rl                # pre-built Relate store, ready to query
    └── index.html             # viewer + scripted agent replay (open it, no install needed)
```

## License

MIT
