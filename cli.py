#!/usr/bin/env python3
"""
cli.py - BrowserGraph command line.

    python cli.py sync                          # (re)build / update the graph from Chrome + Brave
    python cli.py ask "invoice"                 # where did that file come from? (falls back to topic search)
    python cli.py ask "graph database" --mode topic
    python cli.py ask --mode domains            # which sites act as bridges?
    python cli.py ask "sqlite locked" --mode search   # what did I search, and where did it lead?
    python cli.py timeline --start yesterday    # what was I doing? (sessions, searches, downloads)
    python cli.py connect "hnsw index paper" "tiny-hnsw"   # shortest chain linking two things
    python cli.py cypher "MATCH (s:Search) RETURN s.term LIMIT 5"   # read-only Cypher
    python cli.py note invoice-8841.pdf --text "paid on Dec 1" --tag finance --project taxes-2026
    python cli.py recall --project taxes-2026   # what the agent saved (+ graph-suggested additions)
    python cli.py demo                          # rebuild the demo + viewer with a replayed agent session
    python cli.py view                          # export & open an interactive local HTML graph viewer
    python cli.py mcp [--read-only]             # start the MCP server on stdio

Global option: --db PATH  (default: $BROWSERGRAPH_DB or ~/.browsergraph/browsergraph.rl)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from db import GraphLockedError, GraphNotFoundError, open_graph


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def cmd_sync(args: argparse.Namespace) -> int:
    from sync import sync  # imported lazily: `mcp`/`ask` don't need the sqlite reader

    browsers = None if args.browser == "all" else [args.browser]
    try:
        sync(args.db, browsers=browsers, profile=args.profile,
             history_path=args.history_path, full=args.full)
    except (FileNotFoundError, RuntimeError, GraphLockedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    query = " ".join(args.question).strip()
    if args.mode != "domains" and not query:
        print("error: give a file name or some keywords (or use --mode domains)", file=sys.stderr)
        return 2

    try:
        with open_graph(args.db, read_only=True) as g:
            mode = args.mode
            result: dict = {}
            if mode in ("auto", "file"):
                # auto and file both fall back to graph-context search (files whose session trail
                # matches the text); auto then falls back to a topic search.
                result = g.find_file_origin(query, limit=args.limit, include_context=True)
                if result["matches"] or mode == "file":
                    mode = "file"
                else:
                    mode = "topic"
            if mode == "topic":
                result = g.trace_research_session(query, limit=args.limit)
            elif mode == "search":
                result = g.find_searches(query, limit=args.limit)
            elif mode == "domains":
                result = g.top_connected_domains(limit=args.limit)
    except (GraphNotFoundError, GraphLockedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        {"file": _print_file, "topic": _print_topic, "search": _print_search,
         "domains": _print_domains}[mode](result)
    return 0


def _with_graph(fn, db, *, read_only: bool = True) -> int:
    try:
        with open_graph(db, read_only=read_only) as g:
            return fn(g)
    except (GraphNotFoundError, GraphLockedError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _dump(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def cmd_timeline(args: argparse.Namespace) -> int:
    def run(g):
        res = g.timeline(args.start, args.end, limit=args.limit, profile=args.profile or "")
        if args.json or "error" in res:
            _dump(res)
            return 0
        print(f"{res['sessions_found']} session(s) between {res['from']} and {res['to']}")
        for s in res["sessions"]:
            prof = f" [{s['profile']}]" if s.get("profile") else ""
            print(f"\n🕒 {s['start']}{prof}  ({s['minutes']} min, {s['pages_visited']} pages, {', '.join(s['top_domains'])})")
            if s["searched_for"]:
                print("   🔍 " + " / ".join(f'"{t}"' for t in s["searched_for"]))
            print(f"   {s['summary']}")
            for d in s["downloads"]:
                print(f"   ⬇ {d['filename']}")
        return 0
    return _with_graph(run, args.db)


def cmd_connect(args: argparse.Namespace) -> int:
    def run(g):
        res = g.find_connection(args.a, args.b, max_hops=args.max_hops)
        if args.json or "error" in res or not res.get("connected"):
            _dump(res)
            return 0
        print(f"{res['hops']} hops, spanning {res['time_span_hours']} h"
              f"{' (one session)' if res['single_session'] else ' (across sessions)'}:")
        print("   " + res["breadcrumb"])
        return 0
    return _with_graph(run, args.db)


def cmd_cypher(args: argparse.Namespace) -> int:
    def run(g):
        params = json.loads(args.params) if args.params else {}
        _dump(g.run_read_only(args.query, params, limit=args.limit))
        return 0
    return _with_graph(run, args.db)


def cmd_note(args: argparse.Namespace) -> int:
    return _with_graph(lambda g: _dump(g.annotate(args.target, note=args.text or "", tags=args.tag or [],
                                                  project=args.project or "",
                                                  project_description=args.description or "")) or 0,
                       args.db, read_only=False)


def cmd_recall(args: argparse.Namespace) -> int:
    return _with_graph(lambda g: _dump(g.recall(" ".join(args.query), tag=args.tag or "",
                                                project=args.project or "", limit=args.limit)) or 0, args.db)


def cmd_serve(args: argparse.Namespace) -> int:
    from server import serve
    from db import parse_when
    every = 0
    if args.sync_every:
        every = time.time() - parse_when(args.sync_every)   # '15m' -> 900 s
    serve(args.db, port=args.port, sync_every=every)
    return 0


def _print_loops(res: dict) -> None:
    if not res["loops"] and not res["reminders"]:
        print("No open loops. Save your tabs from the browser extension (or `serve` is not running).")
    for r in res["reminders"]:
        flag = "⏰ due" if r["overdue"] else f"⏰ {r['due_at']}"
        print(f"{flag}  {r['text']}  — {r['about'].get('title') or ''}   [{r['id']}]")
    for l in res["loops"]:
        mark = "💤" if l["snoozed_until"] else ("❗" if l["due"] else "  ")
        print(f"{mark}{l['emoji']} [{l['status']:<6}] {l['title'][:70]}  ({l['domain']}, {l['idle']})")
        ctx = l["context"]
        if ctx.get("searched_for"):
            print(f"      🔍 you got there searching \"{ctx['searched_for'][0]}\"")
        if ctx.get("downloads"):
            print(f"      ⬇ you downloaded: {', '.join(ctx['downloads'][:3])}")
        for note in ctx.get("agent_memory", {}).get("notes", [])[:1]:
            print(f"      🧠 {note}")


def cmd_loops(args: argparse.Namespace) -> int:
    def run(g):
        prof = getattr(args, "profile", None) or ""
        if args.nudges:
            for n in g.due_nudges(mark=False, max_items=10, profile=prof):
                print(f"{n['title']}: {n['message']}")
            return 0
        res = g.open_loops(kind=args.kind or "", include_done=args.all, limit=args.limit, profile=prof)
        _dump(res) if args.json else _print_loops(res)
        return 0
    return _with_graph(run, args.db)


def cmd_threads(args: argparse.Namespace) -> int:
    def run(g):
        res = g.loop_threads(max_hops=args.hops, limit=args.limit, profile=getattr(args, "profile", None) or "")
        if args.json:
            _dump(res)
            return 0
        print(res["summary"] + "\n")
        for t in res["threads"]:
            print(f"🧵 {t['name']}")
            for x in t["items"]:
                print(f"   {x['emoji']} {x['title'][:70]}")
            best = max(t["links"], key=lambda l: len(l["through"]), default=None)
            if best and best["through"]:
                print("   ↳ " + " → ".join([best["from"][:30], *best["through"], best["to"][:30]]))
            print()
        if res["standalone"]:
            print("· " + "\n· ".join(f"{x['emoji']} {x['title'][:70]}" for x in res["standalone"]))
        print(f"\n({res['how']})")
        return 0
    return _with_graph(run, args.db)


def cmd_resume(args: argparse.Namespace) -> int:
    def run(g):
        res = g.resume_candidates(days=args.days, limit=args.limit, profile=getattr(args, "profile", None) or "")
        if args.json:
            _dump(res)
            return 0
        print(res["ask"] + "\n")
        for c in res["candidates"]:
            prof = f" [{c['profile']}]" if c.get("profile") else ""
            print(f"↩️ {c['summary']}{prof}")
            for p in c["last_pages"]:
                print(f"     · {p['title'][:80]}")
            for t in c["pending_tabs"]:
                print(f"     ⏳ pending tab: {t['title'][:70]}")
        return 0
    return _with_graph(run, args.db)


def cmd_remind(args: argparse.Namespace) -> int:
    try:
        with open_graph(args.db) as g:
            res = g.remind(args.target, args.text, args.when)
    except (GraphLockedError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _dump(res)
    return 0 if "saved" in res else 1


def cmd_view(args: argparse.Namespace) -> int:
    import webbrowser
    from viewer import write_viewer

    try:
        with open_graph(args.db, read_only=True) as g:
            data = g.export_graph(max_pages=args.max_pages, query=args.query, max_stories=args.max_stories,
                                  profile=getattr(args, "profile", None) or "")
    except (GraphNotFoundError, GraphLockedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    trace = None
    if args.agent_trace:
        from agent_trace import load_recorded
        trace = load_recorded(args.agent_trace)
    title = f"BrowserGraph — {args.query}" if args.query else "BrowserGraph"
    out = write_viewer(data, args.out, title=title, agent_trace=trace)
    print(f"Wrote interactive story viewer to {out.resolve()} ({len(data['nodes'])} nodes, {len(data['edges'])} edges)")
    if not args.no_open:
        webbrowser.open(out.resolve().as_uri())
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Rebuild demo/demo_History, demo/demo.rl and demo/index.html (viewer + agent replay)."""
    import shutil
    import subprocess
    import webbrowser
    from pathlib import Path

    from agent_trace import run_demo_script
    from sync import sync
    from viewer import write_viewer

    demo = Path(__file__).resolve().parent / "demo"
    hist, db = demo / "demo_History", demo / "demo.rl"
    print("1/4  generating a fake Chrome history (demo/demo_History)")
    subprocess.run([sys.executable, str(demo / "make_demo_history.py"), "--out", str(hist)], check=True,
                   stdout=subprocess.DEVNULL)
    print("2/4  building a fresh Relate store (demo/demo.rl)")
    for p in demo.glob("demo.rl*"):
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    sync(db, history_path=hist, full=True, log=lambda m: print("     " + m.strip()))
    from agent_trace import seed_demo_tabs
    n_tabs = seed_demo_tabs(open_graph, db)    # what the extension sends on "Guardar y cerrar todo"
    print(f"     + {n_tabs} open tabs saved and closed (demo/demo_tabs.json)")
    print("3/4  running the scripted agent questions through the MCP tool functions")
    trace = run_demo_script(open_graph, db)
    for i, st in enumerate(trace["steps"], 1):
        print(f"     {i:>2}. {st['call'][:90]}")
    print("4/4  writing the viewer")
    with open_graph(db, read_only=True) as g:
        data = g.export_graph()
    out = write_viewer(data, Path(args.out) if args.out else demo / "index.html",
                       title="BrowserGraph — demo", agent_trace=trace)
    print(f"\nOpen {out.resolve()}  (🤖 Agent tab → ▶ Play)")
    if not args.no_open:
        webbrowser.open(out.resolve().as_uri())
    return 0


def _mcp_config_path(client: str) -> Path:
    home = Path.home()
    if client == "cursor":
        return home / ".cursor" / "mcp.json"
    if client == "codex":
        return home / ".codex" / "config.toml"
    # Claude Desktop
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if sys.platform.startswith("win"):
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return appdata / "Claude" / "claude_desktop_config.json"
    return Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / "Claude" / "claude_desktop_config.json"


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _update_codex_toml(cfg_path: Path, name: str, entry: dict | None) -> bool:
    """Add, update, or remove [mcp_servers.<name>] in ~/.codex/config.toml preserving other sections."""
    import re

    existing = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else ""
    header = f"[mcp_servers.{name}]"
    pattern = re.compile(rf"(?ms)^\[mcp_servers\.{re.escape(name)}\]\s*\n(?:(?!^\[).*\n?)*")
    had_section = bool(pattern.search(existing))
    cleaned = pattern.sub("", existing).rstrip()

    if entry is None:
        if cfg_path.exists():
            cfg_path.write_text((cleaned + "\n") if cleaned else "", encoding="utf-8")
        return had_section

    args_toml = ", ".join(_toml_str(a) for a in entry["args"])
    block = f"{header}\ncommand = {_toml_str(entry['command'])}\nargs = [{args_toml}]\n"
    new_text = (cleaned + "\n\n" + block) if cleaned else block
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(new_text, encoding="utf-8")
    return True


def install_mcp_config(
    client: str = "claude",
    *,
    name: str = "organ",
    db_path: str | None = None,
    read_only: bool = False,
    trace: str | None = None,
    config_path: str | Path | None = None,
    uninstall: bool = False,
) -> tuple[Path, dict]:
    """Add (or remove) Organ in Claude Desktop / Cursor / Codex CLI MCP config without touching other servers."""
    cfg_path = Path(config_path).expanduser() if config_path else _mcp_config_path(client)

    cli_file = str(Path(__file__).resolve())
    args: list[str] = [cli_file]
    if db_path:
        args.extend(["--db", str(Path(db_path).expanduser().resolve())])
    args.append("mcp")
    if read_only:
        args.append("--read-only")
    if trace:
        args.extend(["--trace", str(Path(trace).expanduser().resolve())])
    entry = {"command": sys.executable, "args": args}

    if client == "codex":
        if uninstall:
            removed = _update_codex_toml(cfg_path, name, None)
            return cfg_path, {"removed": removed, "name": name}
        _update_codex_toml(cfg_path, name, entry)
        return cfg_path, entry

    data: dict = {}
    if cfg_path.exists():
        raw = cfg_path.read_text(encoding="utf-8").strip()
        if raw:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError(f"Expected a JSON object in {cfg_path}")
            data = parsed

    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(f"Expected 'mcpServers' to be a JSON object in {cfg_path}")

    if uninstall:
        removed = servers.pop(name, None)
        if cfg_path.exists():
            cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return cfg_path, {"removed": bool(removed), "name": name}

    servers[name] = entry
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return cfg_path, entry


def cmd_privacy(args: argparse.Namespace) -> int:
    from privacy import DEFAULT_BLOCKED_DOMAINS, load_policy, policy_path, save_policy

    pol = load_policy()
    if args.action == "show":
        print(f"Privacy policy : {policy_path()}")
        print(f"Default blocks : {'on' if pol['use_default_blocklist'] else 'off'} "
              f"({len(DEFAULT_BLOCKED_DOMAINS)} sensitive domains + private LANs)")
        print(f"Redact emails  : {'on' if pol['redact_emails'] else 'off'}")
        print(f"Mask home path : {'on' if pol['mask_home_path'] else 'off'}")
        custom = pol.get("blocked_domains", [])
        print(f"Custom blocked : {', '.join(custom) if custom else '(none)'}")
        return 0
    if args.action == "block":
        if not args.domains:
            print("error: specify one or more domains to block (e.g. mail.google.com)", file=sys.stderr)
            return 2
        cur = set(pol.get("blocked_domains", []))
        cur.update(args.domains)
        pol["blocked_domains"] = sorted(cur)
        out = save_policy(pol)
        print(f"Saved {len(pol['blocked_domains'])} custom blocked domain(s) to {out}")
        args.action = "purge"                  # and remove what was stored before it was blocked
    if args.action == "purge":
        with open_graph(args.db) as g:
            res = g.purge_blocked(load_policy())
        if res["domains"]:
            print(f"Removed {res['pages']} page(s), {res['tabs']} saved tab(s) and {res['notes']} note(s) from "
                  f"{len(res['domains'])} blocked domain(s): {', '.join(res['domains'][:12])}"
                  + (" …" if len(res["domains"]) > 12 else ""))
        else:
            print("Nothing stored from blocked domains.")
        return 0
    if args.action == "unblock":
        if not args.domains:
            print("error: specify one or more domains to unblock", file=sys.stderr)
            return 2
        rm = {d.strip().lower().removeprefix("www.") for d in args.domains}
        pol["blocked_domains"] = [d for d in pol.get("blocked_domains", []) if d not in rm]
        out = save_policy(pol)
        print(f"Updated custom blocklist ({len(pol['blocked_domains'])} domain(s)) in {out}")
        return 0
    return 0


def cmd_install_mcp(args: argparse.Namespace) -> int:
    try:
        cfg_path, info = install_mcp_config(
            args.client,
            name=args.name,
            db_path=args.db,
            read_only=args.read_only,
            trace=args.trace,
            config_path=args.config,
            uninstall=args.uninstall,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    label = {"claude": "Claude Desktop", "cursor": "Cursor", "codex": "Codex CLI"}[args.client]
    if args.uninstall:
        status = "Removed" if info["removed"] else "Not found"
        print(f"{status} '{args.name}' in {cfg_path}")
    else:
        print(f"Configured '{args.name}' for {label} in {cfg_path}")
        print(f"  command : {info['command']}")
        print(f"  args    : {' '.join(info['args'])}")
        print(f"\nRestart {label} to load the Organ MCP tools.")
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    from kawaii_loader import KawaiiCLILoader, detect_lang
    from ollama_agent import run_turn

    trace = os.path.abspath(os.path.expanduser(args.trace)) if args.trace else None
    messages: list[dict] = []

    def ask_once(user_text: str) -> str:
        loader = KawaiiCLILoader(lang=detect_lang(user_text))

        def show_tool(name: str, tool_args: dict) -> None:
            brief = ", ".join(f"{k}={v!r}" for k, v in tool_args.items())
            loader.log_line(f"  → {name}({brief})")

        loader.start()
        try:
            reply = run_turn(
                messages, user_text,
                model=args.model, host=args.host,
                db_path=args.db, read_only=args.read_only, trace_path=trace,
                on_tool=show_tool,
            )
        except BaseException:
            loader.stop()
            raise
        loader.celebrate_and_stop()
        return reply

    if args.ask:
        try:
            reply = ask_once(" ".join(args.ask))
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(reply)
        return 0

    print(f"Organ local chat · Ollama ({args.model} @ {args.host}) · type 'exit' to quit")
    if trace:
        print(f"Recording tool calls to {trace}  (replay: python cli.py view --agent-trace {os.path.basename(trace)})")
    while True:
        try:
            user_text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not user_text:
            continue
        if user_text.lower() in ("exit", "quit", "/exit", "/quit"):
            return 0
        try:
            reply = ask_once(user_text)
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"\nOrgan:\n{reply}" if "\n" in reply else f"\nOrgan: {reply}")


def cmd_mcp(args: argparse.Namespace) -> int:
    if args.db:                              # the server reads the path from the environment
        os.environ["BROWSERGRAPH_DB"] = args.db
    if args.read_only:                       # hide the annotation (write) tools
        os.environ["BROWSERGRAPH_READ_ONLY"] = "1"
    if args.trace:                           # record every tool call (JSONL) for `view --agent-trace`
        os.environ["BROWSERGRAPH_TRACE"] = os.path.abspath(os.path.expanduser(args.trace))
    from mcp_server import main as serve
    serve()
    return 0


# --------------------------------------------------------------------------- #
# Pretty printers (plain text; JSON is available with --json)
# --------------------------------------------------------------------------- #

def _print_file(res: dict) -> None:
    if not res["matches"]:
        print(f"No downloaded file matches '{res['query']}'.")
    for m in res["matches"]:
        f, src = m["file"], m["downloaded_from"]
        via = "  [matched via graph context]" if m.get("matched_via") == "graph_context" else ""
        print(f"\n📄 {f['filename']}   ({f['downloaded_at']}){via}")
        print(f"   saved to  : {f['path']}")
        if src:
            print(f"   page      : {src['title']}  <{src['url']}>")
        for t in m["trails"]:
            print(f"   trail ({t['hops']} hops): {t['breadcrumb']}")
        if m.get("note"):
            print(f"   {m['note']}")
        _print_memory(m.get("agent_memory"))


def _print_memory(mem: dict | None) -> None:
    if not mem:
        return
    for n in mem.get("notes", []):
        print(f"   🧠 note: {n}")
    if mem.get("tags"):
        print(f"   🧠 tags: {', '.join(mem['tags'])}")
    if mem.get("projects"):
        print(f"   🧠 projects: {', '.join(mem['projects'])}")


def _print_topic(res: dict) -> None:
    if not res["matches"]:
        print(f"No page matches '{res['keyword']}'.")
    for m in res["matches"]:
        p = m["page"]
        print(f"\n🔎 {p['title']}   ({p['last_visit']})\n   <{p['url']}>")
        for t in m["came_from"]:
            print(f"   ← {t['breadcrumb']}")
        for t in m["led_to"]:
            print(f"   → {t['breadcrumb']}")
        for d in m["downloads"]:
            print(f"   ⬇ {d['filename']} ({d['downloaded_at']})")
        _print_memory(m.get("agent_memory"))


def _print_search(res: dict) -> None:
    if not res["searches"]:
        print(f"No search matches '{res['keyword']}'.")
    for s in res["searches"]:
        print(f"\n🔍 \"{s['term']}\"   ({s['searched_at']})")
        for t in s["led_to"]:
            print(f"   {t['breadcrumb']}")
        for d in s["downloads"]:
            print(f"   ⬇ {d['filename']}  (from {d['from_page']})")


def _print_domains(res: dict) -> None:
    print(f"{'domain':<34}{'score':>7}{'direct':>8}{'gateway':>9}{'bridge':>8}")
    for d in res["domains"]:
        print(f"{d['domain']:<34}{d['bridge_score']:>7}{d['direct_downloads']:>8}"
              f"{d['gateway_downloads']:>9}{d['bridge_paths']:>8}")


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="browsergraph", description="Your browsing history as a local graph.")
    p.add_argument("--db", help="path to the Relate database (default: $BROWSERGRAPH_DB or ~/.browsergraph/browsergraph.rl)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("sync", help="import Chrome/Brave history and downloads into the graph")
    s.add_argument("--browser", choices=["all", "chrome", "brave", "chromium", "edge"], default="all")
    s.add_argument("--profile", help='profile folder name, e.g. "Default" or "Profile 1"')
    s.add_argument("--history-path", help="path to a specific History file (e.g. a copy, or the demo file)")
    s.add_argument("--full", action="store_true", help="ignore the incremental watermark and re-read everything")
    s.set_defaults(func=cmd_sync)

    a = sub.add_parser("ask", help="query the graph from the terminal")
    a.add_argument("question", nargs="*", help="file name fragment or topic keywords")
    a.add_argument("--mode", choices=["auto", "file", "topic", "search", "domains"], default="auto",
                   help="auto: file name, then graph context, then topic (default)")
    a.add_argument("--limit", type=int, default=5)
    a.add_argument("--json", action="store_true", help="raw JSON (same shape the MCP tools return)")
    a.set_defaults(func=cmd_ask)

    v = sub.add_parser("view", help="export a standalone interactive HTML story & graph explorer")
    v.add_argument("--query", help="optional topic/file/domain filter to focus the exported stories")
    v.add_argument("--profile", help="optional browser profile/account filter (e.g. 'Work', 'Profile 4')")
    v.add_argument("--out", default="browsergraph.html", help="output HTML file path (default: browsergraph.html)")
    v.add_argument("--max-pages", type=int, default=400, help="max Page nodes across all stories (default: 400)")
    v.add_argument("--max-stories", type=int, default=60, help="newest N browsing sessions to include (default: 60)")
    v.add_argument("--no-open", action="store_true", help="write the HTML file without opening a browser")
    v.add_argument("--agent-trace", help="JSONL recorded with `mcp --trace` -> adds a 🤖 Agente replay tab")
    v.set_defaults(func=cmd_view)

    d = sub.add_parser("demo", help="rebuild the demo store and open the viewer with a replayed agent session")
    d.add_argument("--out", help="viewer path (default: demo/index.html)")
    d.add_argument("--no-open", action="store_true")
    d.set_defaults(func=cmd_demo)

    t = sub.add_parser("timeline", help="what was I doing? sessions with searches and downloads")
    t.add_argument("--start", help="ISO date/time, 'today', 'yesterday' or relative like 24h / 7d (default: 24h before end)")
    t.add_argument("--end", help="same formats (default: now)")
    t.add_argument("--profile", help="optional browser profile/account filter")
    t.add_argument("--limit", type=int, default=10, help="most recent N sessions")
    t.add_argument("--json", action="store_true")
    t.set_defaults(func=cmd_timeline)

    c = sub.add_parser("connect", help="shortest chain of navigations/downloads/searches between two things")
    c.add_argument("a", help="URL, file name, page-title words or search term")
    c.add_argument("b")
    c.add_argument("--max-hops", type=int, default=6)
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_connect)

    q = sub.add_parser("cypher", help="run a READ-ONLY Cypher query")
    q.add_argument("query")
    q.add_argument("--params", help="JSON object of parameters")
    q.add_argument("--limit", type=int, default=100)
    q.set_defaults(func=cmd_cypher)

    n = sub.add_parser("note", help="annotate a page or file (agent memory layer)")
    n.add_argument("target", help="URL or file name (exact is safest)")
    n.add_argument("--text", help="note text")
    n.add_argument("--tag", action="append", help="tag (repeatable)")
    n.add_argument("--project", help="add to this project")
    n.add_argument("--description", help="project description (first time)")
    n.set_defaults(func=cmd_note)

    r = sub.add_parser("recall", help="list saved notes / tags / projects")
    r.add_argument("query", nargs="*")
    r.add_argument("--tag")
    r.add_argument("--project")
    r.add_argument("--limit", type=int, default=20)
    r.set_defaults(func=cmd_recall)

    sv = sub.add_parser("serve", help="local bridge for the browser extension (save / close tabs, nudges)")
    sv.add_argument("--port", type=int, default=47811)
    sv.add_argument("--sync-every", help="also re-sync browser history this often, e.g. 15m (default: off)")
    sv.set_defaults(func=cmd_serve)

    lp = sub.add_parser("loops", help="open loops: saved tabs and reminders, with their graph context")
    lp.add_argument("--kind", choices=["course", "shopping", "application", "work", "reading", "video", "research", "other"])
    lp.add_argument("--profile", help="optional browser profile/account filter")
    lp.add_argument("--all", action="store_true", help="include finished ones")
    lp.add_argument("--nudges", action="store_true", help="show what would be notified now (does not mark)")
    lp.add_argument("--limit", type=int, default=30)
    lp.add_argument("--json", action="store_true")
    lp.set_defaults(func=cmd_loops)

    th = sub.add_parser("threads", help="group pending items into threads linked by short graph paths that avoid hubs")
    th.add_argument("--profile", help="optional browser profile/account filter")
    th.add_argument("--hops", type=int, default=4)
    th.add_argument("--limit", type=int, default=30)
    th.add_argument("--json", action="store_true")
    th.set_defaults(func=cmd_threads)

    rs = sub.add_parser("resume", help="topics you worked on and left for a day or more, and where you stopped")
    rs.add_argument("--profile", help="optional browser profile/account filter")
    rs.add_argument("--days", type=int, default=45)
    rs.add_argument("--limit", type=int, default=4)
    rs.add_argument("--json", action="store_true")
    rs.set_defaults(func=cmd_resume)

    rm = sub.add_parser("remind", help="schedule a reminder about a page or file")
    rm.add_argument("target", help="URL or file name")
    rm.add_argument("text")
    rm.add_argument("--when", default="tomorrow", help="'tomorrow', 'in 2h', 'en 3d', 'next week' or ISO time")
    rm.set_defaults(func=cmd_remind)

    m = sub.add_parser("mcp", help="start the MCP server (stdio) for Claude Desktop / Cursor / Claude Code")
    m.add_argument("--read-only", action="store_true", help="do not expose the annotation (write) tools")
    m.add_argument("--trace", help="append every tool call and result to this JSONL file (local only)")
    m.set_defaults(func=cmd_mcp)

    im = sub.add_parser("install-mcp", help="auto-register Organ in Claude Desktop, Cursor or Codex CLI")
    im.add_argument("--client", choices=["claude", "cursor", "codex"], default="claude",
                    help="target MCP client (default: claude)")
    im.add_argument("--name", default="organ", help="server name in config (default: organ)")
    im.add_argument("--read-only", action="store_true", help="register in read-only mode")
    im.add_argument("--trace", help="record every tool call to this JSONL file (for `view --agent-trace`)")
    im.add_argument("--config", help="custom path to config file (overrides default client location)")
    im.add_argument("--uninstall", action="store_true", help="remove Organ from the client config")
    im.set_defaults(func=cmd_install_mcp)

    ch = sub.add_parser("chat", help="100% local chat agent over your graph using Ollama (zero cloud)")
    ch.add_argument("--model", default=os.environ.get("ORGAN_OLLAMA_MODEL", "qwen2.5:7b"),
                    help="local Ollama model with tool-calling support (default: qwen2.5:7b)")
    ch.add_argument("--host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
                    help="Ollama server URL (default: http://localhost:11434)")
    ch.add_argument("--read-only", action="store_true", help="disable memory writes (annotate)")
    ch.add_argument("--trace", nargs="?", const="organ-trace.jsonl", metavar="FILE",
                    help="record tool calls to JSONL for `view --agent-trace` (default file: organ-trace.jsonl)")
    ch.add_argument("--ask", nargs="+", help="one-shot question (omit for interactive chat)")
    ch.set_defaults(func=cmd_chat)

    pr = sub.add_parser("privacy", help="inspect or edit the privacy firewall (blocked domains, redaction)")
    pr.add_argument("action", choices=["show", "block", "unblock", "purge"], nargs="?", default="show")
    pr.add_argument("domains", nargs="*", help="domains to block or unblock (e.g. mail.google.com web.whatsapp.com)")
    pr.set_defaults(func=cmd_privacy)
    return p


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
