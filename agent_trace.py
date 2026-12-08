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


def summarize(tool: str, result: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(lines to show, keys to highlight) for one tool result."""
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
            lines.append(f"📄 {f['filename']}" + ("  (por contexto del grafo)" if m.get("matched_via") == "graph_context" else ""))
            for t in m.get("trails", [])[:1]:
                lines.append(f"   {t['breadcrumb']}")
            keys += _trail_urls(m.get("trails", [])[:1])
            mem = m.get("agent_memory")
            if mem and mem.get("notes"):
                lines.append(f"   🧠 {mem['notes'][0]}")
        if not lines:
            lines.append("Ningún archivo coincide.")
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
            lines.append("Ninguna página coincide.")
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
            lines.append("Ninguna búsqueda coincide.")
    elif tool == "what_was_i_doing":
        sessions = result.get("sessions", [])
        lines.append(f"{result.get('sessions_found', 0)} sesión(es) entre {str(result.get('from', ''))[:16]} y {str(result.get('to', ''))[:16]}")
        for s in sessions[-3:]:
            q = (" · 🔍 " + " / ".join(f'"{x}"' for x in s["searched_for"])) if s.get("searched_for") else ""
            lines.append(f"🕒 {s['start'][:16].replace('T', ' ')} · {s['minutes']} min · {s['pages_visited']} págs{q}")
            lines.append(f"   {s['summary']}")
        if sessions:
            last = sessions[-1]
            keys += [p["url"] for p in last.get("pages", [])] + [d["path"] for d in last.get("downloads", [])]
    elif tool == "find_connection":
        if result.get("connected"):
            span = "una sesión" if result.get("single_session") else f"{result.get('time_span_hours')} h, varias sesiones"
            lines.append(f"{result['hops']} saltos ({span})")
            lines.append(result["breadcrumb"])
            for st in result.get("steps", []):
                for k in (st["from"], st["to"]):
                    keys.append(k if k.startswith("http") else f"file:{k}")
        else:
            lines.append(result.get("note", "Sin conexión."))
    elif tool == "annotate":
        sv = result.get("saved", {})
        tgt = sv.get("target", {})
        bits = []
        if sv.get("note_id"):
            bits.append("nota")
        if sv.get("tags"):
            bits.append("tags " + ", ".join(sv["tags"]))
        if sv.get("project"):
            bits.append(f"proyecto «{sv['project']}»")
        lines.append(f"🧠 Guardado en la capa de memoria: {' · '.join(bits)}")
        lines.append(f"   sobre: {tgt.get('title', '')}")
        if tgt:
            keys.append(tgt["key"] if tgt.get("kind") == "Page" else f"file:{tgt['key']}")
    elif tool == "recall":
        for it in result.get("items", [])[:5]:
            extra = (" — " + it["notes"][0]["text"]) if it.get("notes") else ""
            lines.append(f"🧠 {it['title']}{extra}")
            if it.get("location"):
                keys.append(it["location"])
        for sgt in result.get("suggested_additions", [])[:3]:
            lines.append(f"   💡 sugerido por el grafo: {sgt['title']}")
            if sgt.get("location"):
                keys.append(sgt["location"])
        if not lines:
            lines.append("Nada guardado todavía.")
    elif tool == "run_cypher":
        rows = result.get("rows", [])
        lines.append(f"{result.get('row_count', 0)} fila(s)" + (" (truncado)" if result.get("truncated") else ""))
        for r in rows[:5]:
            lines.append("   " + ", ".join(f"{k}={v}" for k, v in r.items()))
    elif tool == "get_top_connected_domains":
        for d in result.get("domains", [])[:5]:
            lines.append(f"{d['domain']}: score {d['bridge_score']} (directas {d['direct_downloads']}, "
                         f"puerta {d['gateway_downloads']}, puente {d['bridge_paths']})")
    elif tool == "get_graph_schema":
        lines.append("Nodos: " + ", ".join(f"{k} {v}" for k, v in result.get("node_labels", {}).items()))
        lines.append("Relaciones: " + ", ".join(f"{k} {v}" for k, v in result.get("relationship_types", {}).items()))
    else:
        lines.append(json.dumps(result, ensure_ascii=False)[:300])
    seen: set[str] = set()
    keys = [k for k in keys if k and not (k in seen or seen.add(k))]
    return lines, keys


def _call_repr(tool: str, args: dict[str, Any]) -> str:
    parts = [f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in args.items() if v not in ("", None, [], {})]
    return f"{tool}({', '.join(parts)})"


def make_step(tool: str, args: dict[str, Any], result: dict[str, Any], question: str = "",
              at: float | None = None) -> dict[str, Any]:
    lines, keys = summarize(tool, result)
    return {"question": question, "tool": tool, "call": _call_repr(tool, args), "lines": lines,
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
        "title": "Sesión real del agente",
        "note": f"Llamadas reales a las herramientas MCP grabadas con --trace ({len(steps)} llamadas). "
                "Se muestran las herramientas y sus resultados; las preguntas y respuestas del chat no se graban.",
        "steps": steps,
    }


# --------------------------------------------------------------------------- #
# Scripted demo (answers computed live)
# --------------------------------------------------------------------------- #

DEMO_SCRIPT: list[tuple[str, str, dict[str, Any]]] = [
    ("¿Qué estaba haciendo ayer?",
     "what_was_i_doing", {"start": "yesterday", "end": "today"}),
    ("Hace unos días arreglé un error de «database is locked». ¿Qué busqué y a dónde me llevó?",
     "find_searches", {"keyword": "database locked"}),
    ("Sí: la solución fue activar WAL. Recuérdalo para la próxima.",
     "annotate", {"target": "https://stackoverflow.com/questions/2740806/python-sqlite-database-is-locked",
                  "note": "La solución fue activar WAL (PRAGMA journal_mode=WAL)", "tags": ["sqlite"],
                  "project": "bug-sqlite-lock", "project_description": "Error 'database is locked'"}),
    ("(conversación nueva) ¿Qué había leído sobre «database is locked»?",
     "trace_research_session", {"keyword": "database is locked", "limit": 1}),
    ("¿De dónde descargué la factura?",
     "find_file_origin", {"filename_query": "invoice"}),
    ("Tengo un .tar.gz de Relate, pero no recuerdo el nombre. Lo encontré leyendo sobre Neo4j.",
     "find_file_origin", {"filename_query": "neo4j"}),
    ("¿Qué relación hay entre la app Inkpath que instalé y Relate?",
     "find_connection", {"a": "Inkpath-0.9.0", "b": "Relate - embedded graph database"}),
    ("¿Qué guardaste del bug de sqlite? ¿Me falta algo?",
     "recall", {"project": "bug-sqlite-lock"}),
    ("¿Qué dominios me llevan a descargar cosas?",
     "get_top_connected_domains", {"limit": 5}),
    ("¿Desde qué búsquedas llegué a GitHub? (consulta libre)",
     "run_cypher", {"query": "MATCH (s:Search)-[:RESULTED_IN]->(:Page)-[:NAVIGATED_TO*1..3]->(p:Page {domain: 'github.com'}) "
                             "RETURN DISTINCT s.term AS busqueda, p.title AS pagina"}),
]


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
    }
    steps = []
    for question, tool, args in DEMO_SCRIPT:
        with open_graph(db_path, read_only=(tool != "annotate")) as g:
            result = dispatch[tool](g, args)
        steps.append(make_step(tool, args, result, question=question))
    return {
        "title": "Demo: un agente usando BrowserGraph",
        "note": "Las preguntas son un guion. Cada resultado lo calcularon las herramientas MCP reales sobre "
                "demo/demo.rl al generar este archivo. Clic en un paso para verlo en el grafo.",
        "steps": steps,
    }
