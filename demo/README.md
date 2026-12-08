# Demo

Everything here is **fake data** — a made-up Chrome history — so the demo is safe to publish and record.

| File | What it is |
|---|---|
| `make_demo_history.py` | Writes `demo_History`, a fake Chrome `History` SQLite file: 7 browsing sessions over 9 days with searches, cross-site trails and 6 downloads, plus a 40-day-old visit to the same Relate pages that must **not** be stitched into the recent trail. `--noise 100000` adds random browsing for benchmarks. |
| `demo.rl` | The Relate store built from it (`sync`). Query it directly: `python cli.py --db demo/demo.rl ask invoice`. |
| `index.html` | The offline viewer **with an agent replay**: open it, go to the 🤖 *Agente* tab, press ▶ *Reproducir*. |

Rebuild all three with one command (≈2 s):

```bash
python cli.py demo            # regenerates demo_History, demo.rl and index.html, then opens it
```

## What the agent replay is (and isn't)

The 10 questions are a script (`DEMO_SCRIPT` in `agent_trace.py`). Every **result** is real: `cli.py demo` runs each
question through the same functions the MCP tools call, against `demo.rl`, and the viewer lights up the cards each
tool returned. Step 3 writes a note with `annotate`; step 4 (a "new conversation") gets that note back from
`trace_research_session`.

To replay a **real** agent session instead (Claude Desktop, Claude Code, Cursor…):

```bash
python cli.py --db demo/demo.rl mcp --trace /tmp/calls.jsonl      # put these args in your MCP client config
# … chat with your agent …
python cli.py --db demo/demo.rl view --agent-trace /tmp/calls.jsonl --out demo/real-session.html
```

`--trace` records tool names, arguments and results only (not the chat), to a local file.

## 2-minute video script

| Time | On screen | Say |
|---|---|---|
| 0:00–0:15 | README top / the viewer | "Your browser already records which page led to which, what you searched, and where every download came from. BrowserGraph turns that into a local Relate graph an agent can reason over — and remember in." |
| 0:15–0:45 | Claude Desktop with the MCP server on `demo/demo.rl`: ask *"I fixed a 'database is locked' error a few days ago — what did I search and where did it lead?"* | "One tool call follows Search → results page → Stack Overflow → docs → the wheel I downloaded. That's a variable-length path with a 30-minute session rule, so unrelated days never get glued together." |
| 0:45–1:05 | Say *"The fix was enabling WAL, remember it."* → new chat → *"What had I read about database locks?"* | "The agent writes to a separate memory layer — notes, tags, projects — never to the history. In a new conversation the note comes back attached to the right page." |
| 1:05–1:25 | *"How is the Inkpath app I installed related to Relate?"* | "`shortestPath` across navigations, downloads and searches: two sessions, 48 hours apart, five hops." |
| 1:25–1:45 | `demo/index.html` → 🤖 Agente → ▶ Reproducir (or your own `--agent-trace` recording) | "Every tool call can be replayed on the graph: each step lights up the pages and files the tool returned." |
| 1:45–2:00 | Terminal: `pytest -q`, `mcp --read-only` | "100% local, one `.rl` file, read-only connections for agent Cypher, 26 tests. Clone it and run `python cli.py demo`." |

Tips: record Claude Desktop live for 0:15–1:25 (that is the part judges score as "uses AI and agentic
capabilities"), start it with `--trace` so you can replay the same session in the viewer at 1:25, use the dark theme,
and zoom the browser to 125% so the cards are readable in the recording.
