"""
agent_trace.py - turn agent tool calls into a replay the HTML viewer can play step by step.

Two sources, one format:
  * the scripted demo (`python cli.py demo`): fixed questions, but every answer is computed live
    by the same Graph methods the MCP tools call, against demo/demo.rl;
  * a REAL agent session: start the server with `python cli.py mcp --trace calls.jsonl`, use it
    from Claude Desktop / Claude Code / Cursor, then `python cli.py view --agent-trace calls.jsonl`.

Each step carries `highlight` keys (page URLs, file paths, "file:<uid>") that the viewer uses to
light up the matching cards on the canvas.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

# --------------------------------------------------------------------------- #
# Result -> short lines + keys to highlight
# --------------------------------------------------------------------------- #


def _trail_urls(trails: list[dict]) -> list[str]:
    return [p["url"] for t in trails for p in t.get("pages", [])]


_P = {
    "en": {
        "by_context": "  (via graph context)", "no_file": "No file matches.", "no_page": "No page matches.",
        "no_search": "No search matches.", "sessions": "{n} session(s) between {a} and {b}", "pages": "pages",
        "one_session": "one session", "many_sessions": "{h} h, several sessions", "hops": "{n} hops ({span})",
        "no_conn": "No connection.", "note": "note", "project": "project «{p}»",
        "saved_mem": "🧠 Saved to the memory layer: {what}", "about": "   about: {t}", "suggested": "   💡 suggested by the graph: {t}",
        "nothing_saved": "Nothing saved yet.", "n_loops": "📌 {n} pending", "n_rems": " · {n} reminder(s)",
        "idle": "{age} untouched", "reminder_for": "⏰ Reminder for {d}: {t}", "not_saved": "Could not save it.",
        "done": "✓ Done", "snoozed": "💤 Snoozed until {d}", "failed": "Could not do it.",
        "rows": "{n} row(s)", "truncated": " (truncated)",
        "domain": "{d}: score {s} (direct {a}, gateway {b}, bridge {c})", "nodes": "Nodes: ", "rels": "Relationships: ",
    },
    "es": {
        "by_context": "  (por contexto del grafo)", "no_file": "Ningún archivo coincide.", "no_page": "Ninguna página coincide.",
        "no_search": "Ninguna búsqueda coincide.", "sessions": "{n} sesión(es) entre {a} y {b}", "pages": "págs",
        "one_session": "una sesión", "many_sessions": "{h} h, varias sesiones", "hops": "{n} saltos ({span})",
        "no_conn": "Sin conexión.", "note": "nota", "project": "proyecto «{p}»",
        "saved_mem": "🧠 Guardado en la capa de memoria: {what}", "about": "   sobre: {t}", "suggested": "   💡 sugerido por el grafo: {t}",
        "nothing_saved": "Nada guardado todavía.", "n_loops": "📌 {n} pendientes", "n_rems": " · {n} recordatorio(s)",
        "idle": "{age} sin mirarla", "reminder_for": "⏰ Recordatorio para {d}: {t}", "not_saved": "No se pudo guardar.",
        "done": "✓ Hecho", "snoozed": "💤 Pospuesto hasta {d}", "failed": "No se pudo.",
        "rows": "{n} fila(s)", "truncated": " (truncado)",
        "domain": "{d}: score {s} (directas {a}, puerta {b}, puente {c})", "nodes": "Nodos: ", "rels": "Relaciones: ",
    },
}
_AGE_ES = (("hours", "horas"), ("hour", "hora"), ("days", "días"), ("day", "día"))


def _age(text: str, lang: str) -> str:
    """Results are computed once (in English); only the unit words need translating."""
    if lang == "es":
        for a, b in _AGE_ES:
            text = text.replace(a, b)
    return text


def summarize(tool: str, result: dict[str, Any], lang: str = "en") -> tuple[list[str], list[str]]:
    """(lines to show, keys to highlight) for one tool result."""
    P = _P["es" if lang == "es" else "en"]
    if not isinstance(result, dict):
        return [str(result)[:300]], []
    if "error" in result:
        lines = [f"⚠ {result['error']}"]
        for c in result.get("candidates", [])[:4]:
            lines.append(f"   · {c['title']}  ({c['kind']})")
        return lines, []

    lines: list[str] = []
    keys: list[str] = []
    if tool == "find_file_origin":
        for m in result.get("matches", [])[:3]:
            f = m["file"]
            keys.append(f["path"])
            if m.get("downloaded_from"):
                keys.append(m["downloaded_from"]["url"])
            lines.append(f"📄 {f['filename']}" + (P["by_context"] if m.get("matched_via") == "graph_context" else ""))
            for t in m.get("trails", [])[:1]:
                lines.append(f"   {t['breadcrumb']}")
            keys += _trail_urls(m.get("trails", [])[:1])
            mem = m.get("agent_memory")
            if mem and mem.get("notes"):
                lines.append(f"   🧠 {mem['notes'][0]}")
        if not lines:
            lines.append(P["no_file"])
    elif tool == "trace_research_session":
        for m in result.get("matches", [])[:2]:
            keys.append(m["page"]["url"])
            lines.append(f"🔎 {m['page']['title']}")
            for t in m.get("came_from", [])[:1]:
                lines.append(f"   ← {t['breadcrumb']}")
            for t in m.get("led_to", [])[:1]:
                lines.append(f"   → {t['breadcrumb']}")
            keys += _trail_urls(m.get("came_from", [])[:1] + m.get("led_to", [])[:1])
            mem = m.get("agent_memory")
            if mem and mem.get("notes"):
                lines.append(f"   🧠 {mem['notes'][0]}")
        if not lines:
            lines.append(P["no_page"])
    elif tool == "find_searches":
        for s in result.get("searches", [])[:2]:
            keys.append(s["results_page"])
            for t in s.get("led_to", [])[:2]:
                lines.append(t["breadcrumb"])
            keys += _trail_urls(s.get("led_to", [])[:2])
            for d in s.get("downloads", []):
                lines.append(f"   ⬇ {d['filename']}")
                if d.get("path"):
                    keys.append(d["path"])
        if not lines:
            lines.append(P["no_search"])
    elif tool == "what_was_i_doing":
        sessions = result.get("sessions", [])
        lines.append(P["sessions"].format(n=result.get("sessions_found", 0), a=str(result.get("from", ""))[:16],
                                          b=str(result.get("to", ""))[:16]))
        for s in sessions[-3:]:
            q = (" · 🔍 " + " / ".join(f'"{x}"' for x in s["searched_for"])) if s.get("searched_for") else ""
            lines.append(f"🕒 {s['start'][:16].replace('T', ' ')} · {s['minutes']} min · {s['pages_visited']} {P['pages']}{q}")
            lines.append(f"   {s['summary']}")
        if sessions:
            last = sessions[-1]
            keys += [p["url"] for p in last.get("pages", [])] + [d["path"] for d in last.get("downloads", [])]
    elif tool == "find_connection":
        if result.get("connected"):
            span = P["one_session"] if result.get("single_session") else P["many_sessions"].format(h=result.get("time_span_hours"))
            lines.append(P["hops"].format(n=result["hops"], span=span))
            lines.append(result["breadcrumb"])
            for st in result.get("steps", []):
                for k in (st["from"], st["to"]):
                    keys.append(k if k.startswith("http") else f"file:{k}")
        else:
            lines.append(result.get("note", P["no_conn"]))
    elif tool == "annotate":
        sv = result.get("saved", {})
        tgt = sv.get("target", {})
        bits = []
        if sv.get("note_id"):
            bits.append(P["note"])
        if sv.get("tags"):
            bits.append("tags " + ", ".join(sv["tags"]))
        if sv.get("project"):
            bits.append(P["project"].format(p=sv["project"]))
        lines.append(P["saved_mem"].format(what=" · ".join(bits)))
        lines.append(P["about"].format(t=tgt.get("title", "")))
        if tgt:
            keys.append(tgt["key"] if tgt.get("kind") == "Page" else f"file:{tgt['key']}")
    elif tool == "recall":
        for it in result.get("items", [])[:5]:
            extra = (" — " + it["notes"][0]["text"]) if it.get("notes") else ""
            lines.append(f"🧠 {it['title']}{extra}")
            if it.get("location"):
                keys.append(it["location"])
        for sgt in result.get("suggested_additions", [])[:3]:
            lines.append(P["suggested"].format(t=sgt["title"]))
            if sgt.get("location"):
                keys.append(sgt["location"])
        if not lines:
            lines.append(P["nothing_saved"])
    elif tool == "list_open_loops":
        loops_, rems = result.get("loops", []), result.get("reminders", [])
        lines.append(P["n_loops"].format(n=len(loops_)) + (P["n_rems"].format(n=len(rems)) if rems else ""))
        for r in rems[:2]:
            lines.append(f"⏰ {r['text']}")
            if r.get("about", {}).get("location"):
                keys.append(r["about"]["location"])
        for l in loops_[:6]:
            ctx = l.get("context", {})
            why = f" — 🔍 «{ctx['searched_for'][0]}»" if ctx.get("searched_for") else ""
            lines.append(f"{l['emoji']} {l['title'][:60]} ({P['idle'].format(age=_age(l['idle'], lang))}){why}")
            keys.append(l["url"])
    elif tool == "group_open_loops":
        import loops as _loops
        lines.append(_loops.msg("threads_summary", lang, n=result.get("pending", 0),
                                t=len(result.get("threads", [])), s=len(result.get("standalone", []))))
        for t in result.get("threads", [])[:3]:
            lines.append(f"🧵 {t['name']}: " + " · ".join(x["title"][:38] for x in t["items"]))
            best = max(t.get("links", []), key=lambda l: len(l["through"]), default=None)
            if best and best.get("through"):
                lines.append("   ↳ " + " → ".join([best["from"][:30], *[x[:34] for x in best["through"]], best["to"][:30]]))
                keys.extend(best.get("through_keys", []))
            keys.extend(x["url"] for x in t["items"])
            if t.get("via") and t["via"].get("key"):
                keys.append(t["via"]["key"])
    elif tool == "suggest_resume":
        cands = result.get("candidates", [])[:3]
        if lang == "es" and cands:
            names = [f"«{c.get('topic', '')}»" for c in cands if c.get("topic")]
            if len(names) == 1:
                lines.append(f"¿Quieres retomar {names[0]}?")
            elif len(names) >= 2:
                lines.append(f"¿Quieres retomar {', '.join(names[:-1])} o {names[-1]}?")
            for c in cands:
                d = int(c.get("days_worked", 1))
                ago = int(c.get("days_ago", 1))
                last_t = c.get("left_off_at", "")
                d_txt = f"{d} día" if d == 1 else f"{d} días"
                ago_txt = f"hace {ago} día" if ago == 1 else f"hace {ago} días"
                lines.append(f"↩️ «{c.get('topic', '')}»: {d_txt} ({ago_txt}). Te quedaste en «{last_t}».")
                keys.extend(p["url"] for p in c.get("last_pages", []))
        else:
            lines.append(result.get("ask", ""))
            for c in cands:
                lines.append("↩️ " + c["summary"])
                keys.extend(p["url"] for p in c.get("last_pages", []))
    elif tool == "remind_me":
        sv = result.get("saved", {})
        if sv:
            lines.append(P["reminder_for"].format(d=str(sv.get("due_at", ""))[:16].replace("T", " "), t=sv.get("text", "")))
            lines.append(P["about"].format(t=sv.get("about", {}).get("title", "")))
            loc = sv.get("about", {}).get("location")
            if loc:
                keys.append(loc)
        else:
            lines.append(result.get("error", P["not_saved"]))
    elif tool == "resolve_loop":
        if result.get("ok"):
            verb = P["done"] if result.get("action") == "done" else P["snoozed"].format(d=str(result.get("until", ""))[:16])
            lines.append(f"{verb}: {result.get('id', '')[4:]}")
        else:
            lines.append(result.get("error", P["failed"]))
    elif tool == "run_cypher":
        rows = result.get("rows", [])
        lines.append(P["rows"].format(n=result.get("row_count", 0)) + (P["truncated"] if result.get("truncated") else ""))
        for r in rows[:5]:
            lines.append("   " + ", ".join(f"{k}={v}" for k, v in r.items()))
    elif tool == "get_top_connected_domains":
        for d in result.get("domains", [])[:5]:
            lines.append(P["domain"].format(d=d["domain"], s=d["bridge_score"], a=d["direct_downloads"],
                                            b=d["gateway_downloads"], c=d["bridge_paths"]))
    elif tool == "get_graph_schema":
        lines.append(P["nodes"] + ", ".join(f"{k} {v}" for k, v in result.get("node_labels", {}).items()))
        lines.append(P["rels"] + ", ".join(f"{k} {v}" for k, v in result.get("relationship_types", {}).items()))
    else:
        lines.append(json.dumps(result, ensure_ascii=False)[:300])
    seen: set[str] = set()
    keys = [k for k in keys if k and not (k in seen or seen.add(k))]
    return lines, keys


def _call_repr(tool: str, args: dict[str, Any]) -> str:
    parts = [f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in args.items() if v not in ("", None, [], {})]
    return f"{tool}({', '.join(parts)})"


def make_step(tool: str, args: dict[str, Any], result: dict[str, Any], question: str = "",
              at: float | None = None, question_es: str = "") -> dict[str, Any]:
    """One replay step, rendered in English and Spanish; the viewer shows the browser's language."""
    lines, keys = summarize(tool, result, "en")
    lines_es, _ = summarize(tool, result, "es")
    return {"question": question, "question_es": question_es or question, "tool": tool,
            "call": _call_repr(tool, args), "lines": lines, "lines_es": lines_es,
            "highlight": keys, "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(at or time.time()))}


# --------------------------------------------------------------------------- #
# Recorded MCP sessions (mcp --trace FILE)
# --------------------------------------------------------------------------- #

def append_call(path: str | Path, tool: str, args: dict[str, Any], result: Any) -> None:
    """Append one tool call to a JSONL trace (used by mcp_server when tracing is on)."""
    rec = {"ts": time.time(), "tool": tool, "args": args, "result": result}
    with open(Path(path).expanduser(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def load_recorded(path: str | Path) -> dict[str, Any]:
    steps = []
    for line in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        steps.append(make_step(rec["tool"], rec.get("args", {}), rec.get("result", {}), at=rec.get("ts")))
    return {
        "title": "Real agent session",
        "title_es": "Sesión real del agente",
        "note": f"Real MCP tool calls recorded with --trace ({len(steps)} calls). Tools and results are shown; "
                "the chat questions and answers are not recorded.",
        "note_es": f"Llamadas reales a las herramientas MCP grabadas con --trace ({len(steps)} llamadas). "
                   "Se muestran las herramientas y sus resultados; las preguntas y respuestas del chat no se graban.",
        "steps": steps,
    }


# --------------------------------------------------------------------------- #
# Scripted demo (answers computed live)
# --------------------------------------------------------------------------- #

#: (question in English, same question in Spanish, tool, args). Text the agent WRITES (notes, reminders)
#: is in English: it becomes data in the graph, shown as-is in both languages.
DEMO_SCRIPT: list[tuple[str, str, str, dict[str, Any]]] = [
    ("Hi, I'm back after a few days. What could I pick up again?",
     "Hola, vuelvo después de unos días. ¿Qué podría retomar?",
     "suggest_resume", {"days": 45, "limit": 3}),
    ("Let's continue with my English lessons. Where did I leave off?",
     "Sigamos con mis clases de inglés. ¿Dónde me quedé?",
     "find_searches", {"keyword": "english", "limit": 5}),
    ("I closed all my tabs with the extension. What did I leave pending?",
     "Cerré todas mis pestañas con la extensión. ¿Qué dejé pendiente?",
     "list_open_loops", {"limit": 8}),
    ("So many tabs... which of these are actually the same task?",
     "Tantas pestañas... ¿cuáles son en realidad la misma tarea?",
     "group_open_loops", {"max_hops": 4}),
    ("Remind me tomorrow about module 3 of the Neo4j cert, the exam is on Friday.",
     "Recuérdame mañana el módulo 3 de la cert de Neo4j, el examen es el viernes.",
     "remind_me", {"target": "https://graphacademy.neo4j.com/courses/neo4j-certification/module-3",
                   "text": "Finish module 3 of the Neo4j certification: the exam is on Friday",
                   "when": "tomorrow"}),
    ("I don't need that shopping cart anymore, close it.",
     "El carrito ya no lo necesito, ciérralo.",
     "resolve_loop", {"loop_id": "tab:https://www.mercadolibre.com.co/carrito", "action": "done"}),
    ("What was I doing yesterday?",
     "¿Qué estaba haciendo ayer?",
     "what_was_i_doing", {"start": "yesterday", "end": "today"}),
    ("A few days ago I fixed a «database is locked» error. What did I search and where did it lead?",
     "Hace unos días arreglé un error de «database is locked». ¿Qué busqué y a dónde me llevó?",
     "find_searches", {"keyword": "database locked"}),
    ("Yes: the fix was enabling WAL. Remember it for next time.",
     "Sí: la solución fue activar WAL. Recuérdalo para la próxima.",
     "annotate", {"target": "https://stackoverflow.com/questions/2740806/python-sqlite-database-is-locked",
                  "note": "The fix was enabling WAL (PRAGMA journal_mode=WAL)", "tags": ["sqlite"],
                  "project": "bug-sqlite-lock", "project_description": "'database is locked' error"}),
    ("(new conversation) What had I read about «database is locked»?",
     "(conversación nueva) ¿Qué había leído sobre «database is locked»?",
     "trace_research_session", {"keyword": "database is locked", "limit": 1}),
    ("Where did I download the invoice from?",
     "¿De dónde descargué la factura?",
     "find_file_origin", {"filename_query": "invoice"}),
    ("I have a Relate .tar.gz but can't remember its name. I found it while reading about Neo4j.",
     "Tengo un .tar.gz de Relate, pero no recuerdo el nombre. Lo encontré leyendo sobre Neo4j.",
     "find_file_origin", {"filename_query": "neo4j"}),
    ("How is the Inkpath app I installed related to Relate?",
     "¿Qué relación hay entre la app Inkpath que instalé y Relate?",
     "find_connection", {"a": "Inkpath-0.9.0", "b": "Relate - embedded graph database"}),
    ("What did you save about the sqlite bug? Am I missing anything?",
     "¿Qué guardaste del bug de sqlite? ¿Me falta algo?",
     "recall", {"project": "bug-sqlite-lock"}),
    ("Which domains lead me to download things?",
     "¿Qué dominios me llevan a descargar cosas?",
     "get_top_connected_domains", {"limit": 5}),
    ("Which searches led me to GitHub? (free-form query)",
     "¿Desde qué búsquedas llegué a GitHub? (consulta libre)",
     "run_cypher", {"query": "MATCH (s:Search)-[:RESULTED_IN]->(:Page)-[:NAVIGATED_TO*1..3]->(p:Page {domain: 'github.com'}) "
                             "RETURN DISTINCT s.term AS search, p.title AS page"}),
]


DEMO_TABS = Path(__file__).resolve().parent / "demo" / "demo_tabs.json"


def seed_demo_tabs(open_graph: Callable, db_path: str | Path, now: float | None = None) -> int:
    """Save + close the fake tabs in demo/demo_tabs.json, exactly as the browser extension would."""
    now = time.time() if now is None else now
    tabs = json.loads(DEMO_TABS.read_text(encoding="utf-8"))["tabs"]
    with open_graph(db_path) as g:
        g.save_tabs([{"url": t["url"], "title": t["title"], "lastAccessed": (now - t["idle_days"] * 86400) * 1000}
                     for t in tabs], close=True, now=now)
    return len(tabs)


def run_demo_script(open_graph: Callable, db_path: str | Path) -> dict[str, Any]:
    """Run DEMO_SCRIPT through the Graph methods behind the MCP tools; one connection per call."""
    dispatch = {
        "what_was_i_doing": lambda g, a: g.timeline(a.get("start"), a.get("end"), limit=a.get("limit", 10)),
        "find_searches": lambda g, a: g.find_searches(a["keyword"], limit=a.get("limit", 5)),
        "annotate": lambda g, a: g.annotate(a["target"], note=a.get("note", ""), tags=a.get("tags", []),
                                            project=a.get("project", ""),
                                            project_description=a.get("project_description", "")),
        "trace_research_session": lambda g, a: g.trace_research_session(a["keyword"], limit=a.get("limit", 5)),
        "find_file_origin": lambda g, a: g.find_file_origin(a["filename_query"], limit=a.get("limit", 3)),
        "find_connection": lambda g, a: g.find_connection(a["a"], a["b"], max_hops=a.get("max_hops", 6)),
        "recall": lambda g, a: g.recall(a.get("query", ""), tag=a.get("tag", ""), project=a.get("project", "")),
        "get_top_connected_domains": lambda g, a: g.top_connected_domains(limit=a.get("limit", 10)),
        "run_cypher": lambda g, a: g.run_read_only(a["query"], a.get("params", {}), limit=a.get("limit", 100)),
        "list_open_loops": lambda g, a: g.open_loops(kind=a.get("kind", ""), limit=a.get("limit", 20)),
        "group_open_loops": lambda g, a: g.loop_threads(max_hops=a.get("max_hops", 4), limit=a.get("limit", 30)),
        "suggest_resume": lambda g, a: g.resume_candidates(days=a.get("days", 45), limit=a.get("limit", 4)),
        "remind_me": lambda g, a: g.remind(a["target"], a["text"], a.get("when", "tomorrow")),
        "resolve_loop": lambda g, a: g.resolve_loop(a["loop_id"], a.get("action", "done"), a.get("days", 1)),
    }
    writes = {"annotate", "remind_me", "resolve_loop"}
    steps = []
    for question, question_es, tool, args in DEMO_SCRIPT:
        with open_graph(db_path, read_only=(tool not in writes)) as g:
            result = dispatch[tool](g, args)
        steps.append(make_step(tool, args, result, question=question, question_es=question_es))
    return {
        "title": "Demo: an agent using Organ",
        "title_es": "Demo: un agente usando Organ",
        "note": "The questions are scripted. Every result was computed by the real MCP tools against demo/demo.rl "
                "when this file was generated. Click a step to see it on the graph.",
        "note_es": "Las preguntas son un guion. Cada resultado lo calcularon las herramientas MCP reales sobre "
                   "demo/demo.rl al generar este archivo. Clic en un paso para verlo en el grafo.",
        "steps": steps,
    }
