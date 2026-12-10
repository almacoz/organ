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

The 16 questions are a script (`DEMO_SCRIPT` in `agent_trace.py`). Every **result** is real: `cli.py demo` runs each
question through the same functions the MCP tools call, against `demo.rl`, and the viewer lights up the cards each
tool returned. Steps 1–4 are the open-loops flow:
- `list_open_loops`;
- `group_open_loops`, where the whole thread lights up on the graph;
- `remind_me` and `resolve_loop`.

Step 7 writes a note with `annotate`. Step 8, a "new conversation", gets that note back from `trace_research_session`.

To replay a **real** agent session instead (Claude Desktop, Claude Code, Cursor…):

```bash
python cli.py --db demo/demo.rl mcp --trace /tmp/calls.jsonl      # put these args in your MCP client config
# … chat with your agent …
python cli.py --db demo/demo.rl view --agent-trace /tmp/calls.jsonl --out demo/real-session.html
```

`--trace` records tool names, arguments and results only (not the chat), to a local file.

## 2-minute video script

**Idea in one line:** *agents remember what you tell them; Organ remembers what you do, and keeps it as a graph,
so every tab keeps its path.* Show the graph doing something a list can't (threads), then the agent using it.

### Before recording (10 min)

1. Pick your data:
   - **Real history:** run `./organ threads` first. If it shows a believable thread, record with it.
   - **The demo:** otherwise run `./start.sh`, which rebuilds it and keeps the bridge on it. Then point Claude at it
     with the `install-mcp` line it prints.
2. Open 30–40 tabs, so the tab strip looks crowded. Show Activity Monitor's memory for 2 seconds if you like.
3. For the "10 days later" shot, point Claude Desktop at the demo graph (`.venv/bin/python cli.py --db demo/demo.rl install-mcp --client claude`,
   restart Claude Desktop) and rehearse the two questions once: *"Hi, I'm back after a few days. What could I pick up again?"*
   then *"Let's continue with my English lessons"*. `./organ resume` shows the same answer in the terminal.
4. Browser zoom 125%, dark or light theme consistently, notifications allowed for Chrome, Claude Desktop restarted.

### Script

| Time | On screen | Voice-over |
|---|---|---|
| 0:00–0:15 | Crowded tab strip, ~40 tabs; a restored session as a messy pile. | "My computer starts slow, my browser is heavy, and I keep forty tabs open because closing them feels like forgetting. When the browser restarts I restore them and it's a pile with no reason. I built Organ on Relate, the embedded Neo4j: your browsing as a graph." |
| 0:15–0:30 | Extension → **Save & close all** → confirm → tabs vanish, the pending page opens. | "One click: every tab goes into a graph on my own disk, one Relate file, and closes. Nothing is uploaded." |
| 0:30–0:50 | **Threads (found by the graph)**; hover the *linked by* chain of the first thread. | "A list shows seven loose tabs. The graph sees two tasks: Relate walks out from every pending tab, never through hubs like Google's homepage, and sees where they meet. The SQLite error, the Relate blog and the hackathon form are one story." |
| 0:50–1:00 | **↗ Open these 3 (unloaded)** → the collapsed purple group. | "They come back without eating my RAM: one collapsed group, unloaded until I click." |
| 1:00–1:40 | Caption "10 days later". New Claude Desktop chat: *"Hi, I'm back after a few days. What could I pick up again?"* → expand `suggest_resume`; Claude answers: pick up «types of machine learning», «english lessons» or «sqlite…»? Then *"Let's continue with my English lessons"* → `find_searches` → the trail of three evenings and "you left off at Unit 12". | "This is the part a list can't do. Days later, a new conversation, no context from me. The agent reads my graph: topics I worked on and left, and where each one stopped. I pick English, and it rebuilds the trail: three evenings, search by search, page by page, down to the unit I was on. Not a guess: every hop is an edge in the graph." |
| 1:40–1:55 | `demo/index.html` → 🤖 **Agent** → step 2 (the trail lights up) or `find_file_origin` (search → page → page → file). | "Every answer is a path you can see. That's why it's a graph: the path is the data. Cypher on Relate, read-only for the agent, all on my machine." |
| 1:55–2:00 | README top: the Neo4j line and the evaluator box. End on `./start.sh`. | "Agents remember what you tell them. Organ remembers what you do. Organ, on Relate by Neo4j." |

Cut list if you run long:
- drop 0:50–1:00 (the reopen shot) and mention it in the voice-over;
- shorten the threads explanation to "they're one story: lock → alternative → Relate → hackathon".

Don't cut the threads shot or the "10 days later" shot: they're the parts only a graph can do.
