# Demo

Everything here is **fake data** — a made-up Chrome history — so the demo is safe to publish and record.

| File | What it is |
|---|---|
| `make_demo_history.py` | Writes `demo_History`, a fake Chrome `History` SQLite file: 9 browsing sessions over 9 days (two of them tie pending tabs into threads) with searches, cross-site trails and 6 downloads, plus a 40-day-old visit to the same Relate pages that must **not** be stitched into the recent trail. `--noise 100000` adds random browsing for benchmarks. |
| `demo_tabs.json` | 8 fake open tabs (a Neo4j certification module, a shopping cart, a Devpost submission form, a Stack Overflow answer…). `cli.py demo` saves and closes them exactly as the browser extension would. |
| `demo.rl` | The Relate store built from it (`sync`). Query it directly: `python cli.py --db demo/demo.rl ask invoice`. |
| `index.html` | The offline viewer **with an agent replay**: open it, go to the 🤖 *Agente* tab, press ▶ *Reproducir*. |

Rebuild all three with one command (≈2 s):

```bash
python cli.py demo            # regenerates demo_History, demo.rl and index.html, then opens it
```

## What the agent replay is (and isn't)

The 13 questions are a script (`DEMO_SCRIPT` in `agent_trace.py`). Every **result** is real: `cli.py demo` runs each
question through the same functions the MCP tools call, against `demo.rl`, and the viewer lights up the cards each
tool returned. Steps 1–3 are the open-loops flow (`list_open_loops`, `remind_me`, `resolve_loop`); step 6 writes a
note with `annotate`; step 7 (a "new conversation") gets that note back from `trace_research_session`.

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
| 0:00–0:15 | A browser with 40 tabs → click the extension → **Guardar y cerrar todo** → the pending page | "Forty tabs is forty things I'm afraid to forget. One click: every tab is saved into a local Relate graph, and closed." |
| 0:15–0:40 | Claude Desktop: *"What did I leave unfinished?"* → `list_open_loops` | "The agent doesn't just list URLs. Each tab is connected in the graph to the search that led there and what I downloaded from it — so it knows *why* I had it open." |
| 0:40–0:55 | *"Remind me tomorrow about the cert, the exam is Friday"* → notification appears (use `remind --when` with a time a minute ahead) | "The agent schedules the reminder in the graph; the extension delivers it. Click it and the tab comes back." |
| 0:55–1:20 | *"Where did I download that .tar.gz of Relate?"* → `find_file_origin` | "Same graph, the original question: search → page → page → download, with a 30-minute session rule so unrelated days never get glued together." |
| 1:20–1:40 | *"The fix was enabling WAL, remember it"* → new chat → the note comes back | "A separate memory layer — notes, tags, projects, reminders. History stays read-only." |
| 1:40–2:00 | `demo/index.html` → 📌 Pendientes, then 🤖 Agente → ▶ Reproducir; `pytest -q` | "Everything replays on the graph. 100% local, one `.rl` file, 31 tests. Clone it and run `python cli.py demo`." |

Tips: record Claude Desktop live for 0:15–1:25 (that is the part judges score as "uses AI and agentic
capabilities"), start it with `--trace` so you can replay the same session in the viewer at 1:25, use the dark theme,
and zoom the browser to 125% so the cards are readable in the recording.
