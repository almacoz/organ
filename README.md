# Organ

### Your browsing as a Neo4j graph, for you and your AI agent

**Organ is built on [Relate by Neo4j](https://relatedb.ai)** (embedded, one local `.rl` file, Cypher).
Every search, page, download and open tab becomes a node, every click an edge, so Cypher paths answer what a
list of URLs can't: *which of my 40 tabs are the same task?* and *which page did this file come from?*
Your AI agent reads the same graph through [MCP](https://modelcontextprotocol.io).
Saving and closing tabs is the entry point; **the graph is the product.**

*Agents remember what you tell them. Organ remembers what you do.*

Built for the Relate by Neo4j Hackathon, theme *"Context, connected"*. Relate mode: **single file**.

> **For evaluators, 3 minutes**
> 1. **See it live, no install:** open the **[interactive demo](https://almacoz.github.io/organ/demo/)** (source: [`demo/index.html`](demo/index.html)) → 🤖 **Agent** tab → ▶ **Play**.
>    The questions are scripted; every answer is computed by the real MCP tools on the demo graph (`demo/demo.rl`).
> 2. **Run it:** `git clone https://github.com/almacoz/organ && cd organ && ./start.sh` (Windows: `start.cmd`).
>    One command, no questions, demo data, your history is never read, and no API key. It opens the dashboard.
> 3. **Where Relate matters:** [Threads](#-threads-which-of-my-40-tabs-are-the-same-task) (hub-pruned neighbourhood
>    expansion in Cypher) and [Where did this come from?](#-where-did-this-come-from) (paths with a session predicate).

The core query, from [`db.py`](db.py) (simplified: the per-profile check is left out, and `$gap` / `$slack` are the session limits):

```cypher
MATCH (src:Page)-[dl:DOWNLOADED]->(f:File)
OPTIONAL MATCH path = (a:Page)-[rs:NAVIGATED_TO*1..3]->(src)
WHERE last(rs).timestamp <= dl.timestamp + $slack
  AND ALL(i IN range(0, size(rs) - 2)
          WHERE rs[i + 1].timestamp - rs[i].timestamp <= $gap)
RETURN f.filename, [n IN nodes(path) | n.title] AS trail
```

### The problem

My computer takes forever to start and the browser feels heavy, and I keep ignoring the 40+ tabs I have open,
because closing them feels like forgetting. When the browser restarts I restore the session and it is a pile with
no order and no reason. Downloads are no better: a file with a meaningless name, and no idea which page it came
from.

### What Organ does

You close your tabs without fear, then prune. Organ saves your open tabs and your Chrome / Brave / Edge history
into a **local graph in Relate (embedded Neo4j: one `.rl` file, Cypher, no server)**. The graph shows which tabs
are really the same task and where every download came from. Your AI agent (Claude Desktop, Cursor, Codex, or a
fully offline Ollama model) reads the same graph through [MCP](https://modelcontextprotocol.io).

```mermaid
flowchart LR
    subgraph IN["What you do"]
        H["Browser history<br/>visits, searches, downloads"]
        T["Open tabs<br/>(extension)"]
    end
    subgraph G["Relate by Neo4j: one local .rl file"]
        S(("Search")) -->|RESULTED_IN| P1(("Page"))
        P1 -->|NAVIGATED_TO| P2(("Page"))
        P2 -->|DOWNLOADED| F(("File"))
        TAB(("Tab")) -->|SHOWS| P1
        N(("Note, Reminder")) -.->|ABOUT| P2
    end
    subgraph OUT["Who reads it, with Cypher"]
        A["Your agent via MCP<br/>Claude, Cursor, Codex, Ollama"]
        X["Extension<br/>threads, reminders"]
        V["Dashboard"]
    end
    H --> G
    T --> G
    G --> A
    G --> X
    G --> V
```

<p align="center"><img src="docs/popup-threads.png" width="620" alt="The extension: 7 pending tabs grouped by the graph into 2 threads, each with the chain of pages that links them"></p>

| | |
|---|---|
| 📌 **Close tabs without fear** | One click saves every tab into the graph and closes it. Get them back **unloaded**, in a collapsed group, so 40 tabs don't eat your RAM. |
| 🧵 **The graph finds the real tasks** | 7 pending tabs, but paths in the graph show **2 threads + 2 loose ends**. Close a whole thread at once. |
| 🕸️ **Context, connected** | Every tab stays linked to the search that led to it, the pages after it and the files you downloaded: `Search → Page → Page → File`. |
| ↩️ **Pick up where you left off** | Come back after days and the agent offers *"pick up «types of machine learning» or «english lessons»?"*, then rebuilds the trail by session: search → pages → downloads, with your notes and the tabs still pending. |
| 👤 **One graph per Chrome profile** | Work and personal accounts never mix in sessions, saved tabs or resume suggestions. Ask the agent for `profile="Work"`. |
| 🧠 **Memory on the nodes** | The agent writes notes, tags and reminders *onto* the pages and files they're about. It can't change your history; it can only *forget* a site you ask it to, after showing you what will go. |
| 🔒 **Local, with a shield** | The graph never leaves your disk. With Ollama nothing leaves at all; with Claude, a privacy firewall strips secrets first. |

## Try it in one minute

**No install:** open the **[live interactive demo](https://almacoz.github.io/organ/demo/)** (or [`demo/index.html`](demo/index.html) locally) → 🤖 **Agent** tab → ▶ **Play**. It replays an agent using the real tools on the demo graph.

**The real thing:**

```bash
git clone https://github.com/almacoz/organ && cd organ
./start.sh            # Windows: start.cmd (double-click works too)
```

No questions asked. The first run installs into `.venv` (~30 s, Python 3.10+), builds the demo graph, keeps the
extension's bridge running and opens the dashboard at `http://127.0.0.1:47811/`. Demo mode never reads your
history; `./start.sh --mine` uses yours, and it stays on your computer.

Then load the extension once: `chrome://extensions` → **Developer mode** → **Load unpacked** → the `extension/`
folder. For Claude Desktop, run the `install-mcp` line `start.sh` prints and restart it.
Everyday use (bridge at login, manual install): see the [reference](docs/REFERENCE.md#install).

---

## Why Neo4j / Relate

A browser records *which visit opened which*, *which page started each download* and *which search produced
which results*. In SQL those are recursive self-joins you write and tune by hand. In Relate they are **paths**,
and paths are what an agent needs to understand how you got somewhere and why. A tab is not a row: a list of URLs
keeps the *thing* and loses the *path*.

### 🧵 Threads: which of my 40 tabs are the same task?

Each pending tab grows its neighbourhood in the graph, one hop at a time, and **refuses to go through hubs**
(`google.com` links to everything and proves nothing). Two tabs share a thread when their neighbourhoods meet
within 4 hops.

```cypher
UNWIND $ids AS x
MATCH (n) WHERE id(n) = x
MATCH (n)-[:NAVIGATED_TO|DOWNLOADED|RESULTED_IN|INCLUDES]-(m)
WITH x, m, COUNT { (m)--() } AS deg
WHERE deg <= $hub                      -- hubs prove nothing
RETURN DISTINCT x, id(m) AS id, labels(m)[0] AS kind, coalesce(m.url, m.uid, m.term, m.name) AS key
```

<p align="center"><img src="docs/graph-thread.png" width="760" alt="Viewer: the agent's group_open_loops step lights up the chain SQLite error → search → Relate blog → hackathon page → Devpost form and Cypher docs"></p>

In the demo, a Stack Overflow tab about *"database is locked"*, the Cypher docs and the Devpost form are three tabs
opened days apart. The graph shows the story: you hit the SQLite lock, searched for an alternative, found
*Meet Relate by Neo4j*, found the hackathon, and opened both the form and the docs from it. A bookmark folder or a
vector index can't know that. Pruning hubs while expanding keeps it fast: **0.24 s for 22 pending tabs on a
42 000-page graph with three 4 000-link hubs**.

### 🔍 Where did this come from?

```mermaid
flowchart LR
    S["🔍 sqlite database is locked python"] -->|RESULTED_IN| P1["Google results"]
    P1 -->|NAVIGATED_TO| P2["Stack Overflow"]
    P2 -->|NAVIGATED_TO| P3["aiosqlite · PyPI"]
    P3 -->|DOWNLOADED| F1["📄 aiosqlite.whl"]
    N1["🧠 Note: fix was enabling WAL"] -.->|ABOUT| P2
    T1["📌 Tab: parked"] -.->|SHOWS| P2
```

Variable-length Cypher paths with a **session predicate** (each hop within 30 minutes of the previous one) answer
*"where did this file come from?"*, even by a page seen three hops before the download, and
`find_connection` finds a 5-hop chain across two sessions 48 hours apart.

| Question to the agent | Bookmarks / flat SQL | Organ on Relate |
|---|---|---|
| *"I closed 40 tabs. What matters?"* | 40 forgotten URLs | Loops ranked by kind and staleness, each with the search, downloads and notes that explain it |
| *"Which of these are the same task?"* | Can't tell | Threads: paths of ≤ 4 hops that avoid hubs, with the linking chain |
| *"Where did `relate-cli.tar.gz` come from?"* | A filename and a download URL | `Search → blog → docs → releases → file` |
| *"How is Inkpath related to Relate?"* | Invisible | 5-hop chain across sessions 48 h apart |
| *"Remember this for my project"* | Lost in chat history | Stored on the node; comes back in later answers |

**How it uses Relate.** Mode `single-file` (`.rl`): personal, local data needs no server, survives restarts, is
trivial to back up or delete, allows concurrent read-only agent connections and keeps writes transactional.
Cypher features used: `MERGE` upserts in `UNWIND` batches, variable-length paths with a per-hop time predicate,
`shortestPath` over three relationship types, a `COUNT {}` degree subquery that prunes hubs, and Relate's
**read-only connections** as the security boundary for agent-written Cypher.

---

## Local by design, with a shield for cloud agents

| Data | Where it lives / goes |
|---|---|
| History, downloads, searches, notes, reminders | A local Relate file, `~/.browsergraph/browsergraph.rl`. Never uploaded; Organ makes no network requests. |
| Open tabs | Extension → `127.0.0.1:47811` only. The bridge rejects web pages and other hosts. |
| Answers with **Ollama** (`./organ chat`) | The model runs on your machine: **nothing leaves the computer**. |
| Answers with **Claude / Cursor / Codex** | Only the tool results the agent asked for leave, after the shield. |

The shield ([`privacy.py`](privacy.py)) works when history is stored and on **every MCP response**: blocked
domains (password managers, banks, `localhost`) never enter the graph; OAuth codes, tokens and API keys become
`REDACTED`; emails become `[REDACTED_EMAIL]`; invisible prompt-injection characters are stripped. Agents get
**read-only** Relate connections; the write tools only touch notes, tags, projects and reminders, and `forget_site`
only removes a site after a preview and your yes.
Details: [reference](docs/REFERENCE.md#3-local-by-design-with-a-shield-for-cloud-agents).

Two things worth knowing:
- **Blocked domains also apply to saved tabs.** A password manager or bank tab is neither stored nor closed by *Save & close*.
- **AI-thread snapshots are opt-in and best effort.** Off by default. If you turn on the extension's checkbox, pressing
  *Save* copies the visible text of an AI thread (Google AI Mode, ChatGPT, Claude, Gemini, Perplexity) so an agent can
  answer after the link expires. It is stored locally, cut to 8 KB, and stripped of secrets, emails and home paths with
  regular expressions, which cannot catch every kind of personal data. Agents can read it with `get_page_snapshot`;
  `forget_annotation` removes it. Only tested on Gemini so far.

---

## What an agent does with it

Tool calls recorded from the MCP server on [`demo/demo.rl`](demo/demo.rl) (trimmed):

```text
User: Hi, I'm back after a few days. What could I pick up again?
→ suggest_resume()
  Want to pick up «types of machine learning», «english lessons» or «sqlite database is locked python»?
  ↩️ «english lessons»: worked on it 3 days, last time 6 days ago. You left off at «Unit 12 - BBC Learning English».

User: Let's continue with my English lessons. Where did I leave off?
→ find_searches(keyword="english")
  🔍 "english phrasal verbs list" → Phrasal verbs list → Phrasal verbs starting with T → Unit 12 - BBC Learning English
  🔍 "english grammar past perfect exercises" → Past perfect exercise 1 → Past perfect exercise 2

User: I closed all my tabs. What did I leave pending?
→ list_open_loops()
  ⏰ Finish module 3 of the Neo4j certification: the exam is on Friday
  🛠 Python SQLite: database is locked - Stack Overflow (2 days) — 🔍 "sqlite database is locked python"
  …

User: So many tabs... which of these are actually the same task?
→ group_open_loops()
  8 pending items, but the graph links them into 2 threads + 3 standalone
  🧵 Relate Hackathon: Submit your project · database is locked · Cypher support
     ↳ Submit → Relate Hackathon → Meet Relate by Neo4j → 🔍 sqlite alternative embedded graph database → Stack Overflow

User: The fix for the SQLite thing was enabling WAL. Remember it.
→ annotate(target="https://stackoverflow.com/questions/2740806/…", note="Fix was enabling WAL", tags=["sqlite"])

(new conversation)
User: What had I read about "database is locked"?
→ trace_research_session(keyword="database is locked")
  ← 🔍 "sqlite database is locked python" → Google → Stack Overflow → sqlite3 docs → Write-Ahead Logging
  agent_memory: notes ["Fix was enabling WAL"], tags ["sqlite"]
```

## Where this goes next: auditing what agents browse

*Roadmap. Not built yet; everything above is.*

Agents now do research on the web for us, and afterwards nobody can answer: which pages did it really visit, in
what order, and which one made it say that? Organ already stores navigation as a graph, which is the shape that
question needs.

- **Who browsed.** Mark every visit as `human` or `agent` (by browser profile or by the agent's session), so one
  graph holds both. Today an agent driving your own browser leaves visits that look like yours.
- **A claim, traced to its path.** From a sentence in an agent's report back to `Search → Page → Page`, plus the
  pages it opened but never cited.
- **Drift and prompt injection.** Flag trails that leave the task, such as a page that sent the agent to a domain
  nobody asked for. The path shows the exact hop that caused it.
- **Replay.** Open an agent's research session in the viewer, step by step, like the demo replay.

The pieces that exist: the session predicate that rebuilds a trail in order, `trace_research_session`, the privacy
shield, the viewer replay, and `mcp --trace`, which already records every tool call an agent makes on Organ. What
is missing is the `actor` tag and a collector for agent-driven browsers, whose visits don't reach the Chrome
history Organ reads today.

## What it uses, API keys and AI disclosure

- **Relate capabilities:** embedded single-file mode (`.rl`) through the `relate-db` Python package, Cypher
  (`MERGE`, variable-length paths, `shortestPath`, `COUNT {}` subqueries), read-only connections, and an MCP server
  that exposes the graph to agents.
- **Third-party:** the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`mcp`), a
  Chrome Manifest V3 extension, and optionally [Ollama](https://ollama.com) for the offline chat. The viewer is one
  local HTML file with no external requests.
- **API keys: none needed.** Organ itself never calls an LLM. The agent is whatever MCP client you already use
  (Claude Desktop, Cursor, Codex): you configure that client with your own account, and Organ only answers its
  tool calls. The optional offline chat (`./organ chat`) uses a local Ollama model, default `qwen2.5:7b`, with no key.
  The demo replay in `demo/index.html` needs neither.
- **AI-assisted development:** a large part of the code, tests and documentation was written with AI help.
  Claude (Anthropic) was the main coding assistant and Gemini helped polish README text. The idea, the design
  decisions and the testing on real browsing history are mine. All work was done during the Contest Period (first
  commit December 8, 2026).

## More

- [`docs/REFERENCE.md`](docs/REFERENCE.md): the extension in detail, graph model, session predicate, CLI, MCP tools, safety model, performance, limitations, project layout.
- [`demo/README.md`](demo/README.md): the demo and the 2-minute video script.

## License

MIT
