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

The 14 questions are a script (`DEMO_SCRIPT` in `agent_trace.py`). Every **result** is real: `cli.py demo` runs each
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
3. Two minutes before the reminder shot, schedule it:
   `.venv/bin/python cli.py --db demo/demo.rl remind https://graphacademy.neo4j.com/courses/neo4j-certification/module-3 "Finish module 3, the exam is Friday" --when "in 2m"`.
   Opening the popup also checks for due reminders, so it appears on time.
4. Browser zoom 125%, dark or light theme consistently, notifications allowed for Chrome, Claude Desktop restarted.

### Script

| Time | On screen | Voice-over |
|---|---|---|
| 0:00–0:12 | Crowded tab strip, ~40 tabs; a browser restart with the restored session as a messy pile (or Activity Monitor for 2 s). | "My computer starts slow, my browser is heavy, and I have forty tabs I keep ignoring. When the browser restarts I restore them and it's a pile with no reason. And my downloads: a file with a strange name, no idea where it came from. So I built Organ, on Relate, the embedded Neo4j." |
| 0:12–0:25 | Click the extension → **Save & close all** → confirm → the pending page opens. | "One click: every tab goes into a graph on my own disk, one Relate file, and closes. Nothing is uploaded." |
| 0:25–0:50 | Scroll to **Threads (found by the graph)**. Hover the *linked by* chain of the first thread. | "A list would show me seven loose tabs. The graph sees two tasks. Relate walks the graph out from every pending tab, never through hubs like Google's homepage, and sees where they meet. This Stack Overflow error, the Relate blog and the hackathon form were opened days apart, but they're one story: I hit a SQLite lock, searched for an alternative, found Relate, found this hackathon." |
| 0:50–1:00 | Click **↗ Open these 3 (unloaded)** → the collapsed purple group appears in the tab strip. | "And they come back without eating my RAM: one collapsed group, unloaded until I click." |
| 1:00–1:25 | Claude Desktop: *"What did I leave pending, and which of these are the same task?"* Expand the `list_open_loops` / `group_open_loops` calls. Then: *"Remind me tomorrow about module 3, the exam is on Friday."* → `remind_me`. | "Claude reads the same graph through MCP. It knows *why* each tab exists: the search that led there, what I downloaded, my notes. When it schedules a reminder, it writes it onto that page's node." |
| 1:25–1:35 | The notification you scheduled pops up → click **Open** → the course tab comes back. | "The agent schedules, the extension delivers." |
| 1:35–1:50 | `demo/index.html` → 🤖 **Agent** → step 2 (the thread lights up), then the `find_file_origin` step (search → page → page → file). | "Every answer is a path you can see. Search, page, page, download, even across days. That's context, connected." |
| 1:50–2:00 | README section *Local by design*: the data table and the shield bullets. End on `./start.sh`. | "Agents remember what you tell them. Organ remembers what you do, and as a graph, every tab keeps its path. All local; one command to try it. Organ." |

Cut list if you run long:
- drop 1:25–1:35 (the notification), and mention it in the voice-over instead;
- shorten the threads explanation to "they're one story: lock → alternative → Relate → hackathon".

Don't cut the threads shot: it's the part only a graph can do.
