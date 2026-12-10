"""
viewer.py - generate a 100% local, zero-CDN Miro-style interactive whiteboard for BrowserGraph.

Features:
  * Full-bleed infinite whiteboard canvas with floating islands (collapsible Stories drawer,
    floating toolbar, tabbed Inspector, and bottom-right zoom bar).
  * Dual themes: crisp Light (paper whiteboard) and sleek Dark (midnight studio) toggle,
    persisted in localStorage.
  * Left-to-right causal story layout, hot-node highlights, source chips, direct site opening,
    and local image thumbnails + Lightbox modal + PDF badges.
  * 100% offline: no external scripts, fonts, or network calls.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".avif"}
_ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".dmg", ".pkg"}
_DOC_EXTS = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".txt", ".md", ".rtf"}


def _classify_file(path_str: str, mime_type: str) -> str:
    ext = Path(path_str.replace("\\", "/")).suffix.lower()
    mime = (mime_type or "").lower()
    if ext == ".pdf" or "pdf" in mime:
        return "pdf"
    if ext in _IMAGE_EXTS or mime.startswith("image/"):
        return "image"
    if ext in _ARCHIVE_EXTS or any(k in mime for k in ("zip", "gzip", "tar", "compressed")):
        return "archive"
    if ext in _DOC_EXTS or any(k in mime for k in ("word", "excel", "sheet", "text/", "csv")):
        return "doc"
    return "other"


def _enrich_files(graph_data: dict[str, Any]) -> dict[str, Any]:
    """Attach local file type, existence check, and file:// URI for previews (100% local)."""
    enriched = copy.deepcopy(graph_data)
    for node in enriched.get("nodes", []):
        if node.get("kind") != "file":
            continue
        raw_path = node.get("path") or ""
        node["file_kind"] = _classify_file(raw_path, node.get("mime_type") or "")
        exists = False
        file_uri = ""
        if raw_path:
            try:
                p = Path(raw_path).expanduser()
                if p.is_file():
                    exists = True
                    file_uri = p.resolve().as_uri()
            except OSError:
                pass
        node["exists"] = exists
        node["file_uri"] = file_uri
    return enriched


def render_html(graph_data: dict[str, Any], *, title: str = "Organ",
                agent_trace: dict[str, Any] | None = None) -> str:
    """Return a standalone interactive HTML document visualizing `graph_data`.

    `agent_trace` (see agent_trace.py) adds a 🤖 Agente tab that replays tool calls step by step.
    """
    enriched = _enrich_files(graph_data)
    if agent_trace:
        enriched["agent_trace"] = agent_trace
    payload = json.dumps(enriched, ensure_ascii=False).replace("</", "<\\/")
    safe_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _TEMPLATE.replace("__TITLE__", safe_title).replace("__GRAPH_JSON__", payload)


def write_viewer(graph_data: dict[str, Any], out_path: str | Path, *, title: str = "Organ",
                 agent_trace: dict[str, Any] | None = None) -> Path:
    path = Path(out_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(graph_data, title=title, agent_trace=agent_trace), encoding="utf-8")
    return path


_TEMPLATE = """<!doctype html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ — Whiteboard</title>
<style>
  :root,
  [data-theme="light"] {
    color-scheme: light;
    --canvas: #f5f6f9;
    --surface: rgba(255, 255, 255, 0.94);
    --surface-solid: #ffffff;
    --surface-2: #f4f6fa;
    --surface-3: #e9eef6;
    --border: rgba(15, 23, 42, 0.09);
    --border-strong: rgba(15, 23, 42, 0.18);
    --text: #181c2e;
    --muted: #64708a;
    --accent: #4262ff;
    --accent-hover: #3250e5;
    --accent-soft: #eef2ff;
    --page: #4262ff;
    --hot: #f97316;
    --file: #10b981;
    --nav: #9aa7bd;
    --dl: #f59e0b;
    --card-fill: #ffffff;
    --card-stroke: #dfe5f0;
    --grid-dot: rgba(100, 116, 139, 0.25);
    --grid-iso: rgba(100, 116, 139, 0.065);
    --vignette-in: rgba(255, 255, 255, 0.72);
    --vignette-out: rgba(226, 232, 240, 0.35);
    --shadow-float: 0 8px 28px rgba(15, 23, 42, 0.09), 0 2px 6px rgba(15, 23, 42, 0.05);
    --shadow-sm: 0 1px 3px rgba(15, 23, 42, 0.06);
    --open-bg: #f1f5f9;
    --open-hover: #e0e7ff;
    --pdf-bg: #fef2f2;
    --pdf-border: #fecaca;
    --hot-pill-bg: #fff7ed;
    --hot-pill-border: #fed7aa;
    --hot-pill-text: #c2410c;
    --file-pill-bg: #ecfdf5;
    --file-pill-border: #a7f3d0;
    --file-pill-text: #047857;
  }

  [data-theme="dark"] {
    color-scheme: dark;
    --canvas: #10131a;
    --surface: rgba(24, 28, 38, 0.92);
    --surface-solid: #181c26;
    --surface-2: #202534;
    --surface-3: #2a3044;
    --border: rgba(255, 255, 255, 0.08);
    --border-strong: rgba(255, 255, 255, 0.17);
    --text: #eef2fa;
    --muted: #93a0b8;
    --accent: #6382ff;
    --accent-hover: #7994ff;
    --accent-soft: rgba(99, 130, 255, 0.16);
    --page: #6382ff;
    --hot: #fb923c;
    --file: #34d399;
    --nav: #5c6b89;
    --dl: #fbbf24;
    --card-fill: #1b202e;
    --card-stroke: #2c344a;
    --grid-dot: rgba(148, 163, 184, 0.18);
    --grid-iso: rgba(148, 163, 184, 0.045);
    --vignette-in: rgba(30, 38, 56, 0.35);
    --vignette-out: rgba(7, 9, 14, 0.65);
    --shadow-float: 0 12px 32px rgba(0, 0, 0, 0.48), 0 2px 8px rgba(0, 0, 0, 0.32);
    --shadow-sm: 0 2px 6px rgba(0, 0, 0, 0.28);
    --open-bg: #252c3f;
    --open-hover: #333d57;
    --pdf-bg: rgba(220, 38, 38, 0.14);
    --pdf-border: rgba(239, 68, 68, 0.35);
    --hot-pill-bg: rgba(249, 115, 22, 0.16);
    --hot-pill-border: rgba(249, 115, 22, 0.35);
    --hot-pill-text: #fdba74;
    --file-pill-bg: rgba(16, 185, 129, 0.16);
    --file-pill-border: rgba(16, 185, 129, 0.35);
    --file-pill-text: #6ee7b7;
  }

  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    width: 100%;
    height: 100%;
    overflow: hidden;
    font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--canvas);
    color: var(--text);
    -webkit-font-smoothing: antialiased;
  }

  /* Full-bleed Miro whiteboard */
  .board {
    position: fixed;
    inset: 0;
    background-color: var(--canvas);
    background-image:
      radial-gradient(circle at 50% 42%, var(--vignette-in) 0%, var(--vignette-out) 100%),
      linear-gradient(30deg, var(--grid-iso) 1px, transparent 1px),
      linear-gradient(150deg, var(--grid-iso) 1px, transparent 1px),
      radial-gradient(var(--grid-dot) 1.15px, transparent 1.15px);
    background-size: 100% 100%, 48px 83px, 48px 83px, 24px 24px;
    transition: background-color 0.22s ease;
  }
  svg#svg {
    width: 100%;
    height: 100%;
    display: block;
    cursor: grab;
  }
  svg#svg.dragging { cursor: grabbing; }

  /* Floating islands (Miro UI chrome) */
  .island {
    position: fixed;
    background: var(--surface);
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
    border: 1px solid var(--border);
    box-shadow: var(--shadow-float);
    border-radius: 14px;
    z-index: 10;
    transition: background 0.2s, border-color 0.2s, transform 0.2s, opacity 0.2s;
  }

  /* Top-left brand + panel toggle + search */
  .bar-tl {
    top: 14px;
    left: 14px;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 10px;
  }
  .logo-dot {
    width: 26px;
    height: 26px;
    border-radius: 8px;
    background: linear-gradient(135deg, #4262ff 0%, #6382ff 100%);
    color: #fff;
    font-weight: 800;
    font-size: 13px;
    display: grid;
    place-items: center;
    flex-shrink: 0;
  }
  .brand-name {
    font-weight: 700;
    font-size: 14px;
    letter-spacing: -0.02em;
    padding-right: 4px;
  }
  .divider-v {
    width: 1px;
    height: 20px;
    background: var(--border);
  }
  .search-input {
    width: 210px;
    padding: 6px 10px;
    border-radius: 9px;
    border: 1px solid transparent;
    background: var(--surface-2);
    color: var(--text);
    font-size: 12.5px;
    outline: none;
    transition: all 0.15s;
  }
  .search-input:focus {
    width: 260px;
    background: var(--surface-solid);
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  /* Top-center story controls */
  .bar-tc {
    top: 14px;
    left: 50%;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 8px;
  }
  @media (max-width: 1180px) {
    .bar-tc { left: auto; right: 14px; transform: none; }
    .bar-tr { top: 68px !important; }
  }

  /* Top-right actions + theme switch */
  .bar-tr {
    top: 14px;
    right: 14px;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 8px;
  }

  /* Buttons & segmented pills */
  .seg {
    display: inline-flex;
    background: var(--surface-2);
    border-radius: 10px;
    padding: 3px;
    gap: 2px;
  }
  .seg button {
    border: none;
    box-shadow: none;
    background: transparent;
    padding: 5px 10px;
    border-radius: 7px;
    font-size: 12px;
    color: var(--muted);
  }
  .seg button.active {
    background: var(--surface-solid);
    color: var(--text);
    font-weight: 600;
    box-shadow: var(--shadow-sm);
  }
  button, .btn-link, select {
    font-family: inherit;
    font-size: 12.5px;
    font-weight: 500;
    color: var(--text);
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 6px 10px;
    cursor: pointer;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: all 0.14s ease;
  }
  button:hover, .btn-link:hover { background: var(--surface-2); }
  select {
    background: var(--surface-2);
    border-color: var(--border);
    padding: 5px 9px;
    font-size: 12px;
  }
  button.primary, .btn-link.primary {
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }
  button.primary:hover, .btn-link.primary:hover { background: var(--accent-hover); }
  button.icon-btn {
    padding: 6px 8px;
    font-size: 14px;
    line-height: 1;
  }
  button.icon-btn.on {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .lang-seg {
    display: inline-flex;
    background: var(--surface-2);
    border-radius: 8px;
    padding: 2px;
    gap: 1px;
  }
  .lang-seg button {
    border: none;
    box-shadow: none;
    background: transparent;
    padding: 4px 7px;
    border-radius: 6px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.03em;
    color: var(--muted);
  }
  .lang-seg button.active {
    background: var(--surface-solid);
    color: var(--text);
    box-shadow: var(--shadow-sm);
  }

  /* Left floating drawer: Stories */
  .drawer-left {
    top: 68px;
    left: 14px;
    bottom: 62px;
    width: 306px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .drawer-left.collapsed {
    transform: translateX(-330px);
    opacity: 0;
    pointer-events: none;
  }
  .drawer-head {
    padding: 12px 14px 10px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .drawer-head h2 {
    margin: 0;
    font-size: 12.5px;
    font-weight: 700;
    color: var(--text);
  }
  .count-pill {
    font-size: 11px;
    font-weight: 600;
    color: var(--muted);
    background: var(--surface-2);
    padding: 2px 8px;
    border-radius: 999px;
  }
  .story-list {
    overflow-y: auto;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    flex: 1;
  }
  .story-card {
    background: var(--surface-solid);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 10px 12px;
    cursor: pointer;
    box-shadow: var(--shadow-sm);
    transition: transform 0.14s, border-color 0.14s, box-shadow 0.14s;
  }
  .story-card:hover {
    transform: translateY(-1px);
    border-color: var(--border-strong);
  }
  .story-card.active {
    border-color: var(--accent);
    background: var(--accent-soft);
    box-shadow: 0 0 0 2px var(--accent-soft);
  }
  .story-title {
    font-size: 13px;
    font-weight: 600;
    line-height: 1.35;
    margin-bottom: 7px;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .story-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    font-size: 11px;
  }
  .pill {
    padding: 2px 7px;
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-weight: 500;
  }
  .pill.hot { background: var(--hot-pill-bg); color: var(--hot-pill-text); border: 1px solid var(--hot-pill-border); }
  .pill.file { background: var(--file-pill-bg); color: var(--file-pill-text); border: 1px solid var(--file-pill-border); }
  .seg-sm button { font-size: 11.5px; padding: 5px 7px; white-space: nowrap; }
  #drawer-left .drawer-head { padding: 10px 8px 8px; gap: 4px; }
  .day-head {
    font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .04em;
    color: var(--muted); padding: 8px 4px 0;
  }
  .day-head:first-child { padding-top: 0; }
  .story-row { display: flex; gap: 8px; align-items: baseline; }
  .story-time { font-size: 11px; color: var(--muted); font-variant-numeric: tabular-nums; flex: none; }
  .story-row .story-title { margin-bottom: 0; }
  .story-sub { margin: 4px 0 0 42px; font-size: 11px; color: var(--muted);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .story-sub b { color: var(--file-pill-text); font-weight: 600; }
  .story-files { list-style: none; margin: 6px 0 0 42px; padding: 0; font-size: 12px; }
  .story-files li { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding: 1px 0; }
  .file-row { padding: 8px 10px; }
  .loop-due { border-left: 3px solid var(--hot); }
  .file-row .story-title { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .story-sources {
    margin-top: 6px;
    font-size: 11px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* Right floating drawer: Tabbed Inspector */
  .drawer-right {
    top: 68px;
    right: 14px;
    bottom: 62px;
    width: 312px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .drawer-right.collapsed {
    transform: translateX(340px);
    opacity: 0;
    pointer-events: none;
  }
  .tabs {
    display: flex;
    gap: 4px;
    padding: 8px;
    border-bottom: 1px solid var(--border);
  }
  .tabs button {
    flex: 1;
    min-width: 0;
    white-space: nowrap;
    flex-wrap: nowrap;
    gap: 3px;
    padding-left: 4px !important;
    padding-right: 4px !important;
    justify-content: center;
    font-size: 12px;
    padding: 6px 8px;
    color: var(--muted);
  }
  .tabs button.active {
    background: var(--accent-soft);
    color: var(--accent);
    font-weight: 600;
  }
  .tab-body {
    overflow-y: auto;
    padding: 14px;
    flex: 1;
  }
  .tab-pane { display: none; }
  .tab-pane.active { display: block; }

  .section-label {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--muted);
    margin: 14px 0 7px;
  }
  .section-label:first-child { margin-top: 0; }
  .detail-title {
    font-size: 15px;
    font-weight: 700;
    margin: 0 0 6px;
    line-height: 1.35;
    word-break: break-word;
  }
  .meta {
    font-size: 12px;
    color: var(--muted);
    word-break: break-all;
    margin: 4px 0;
    line-height: 1.45;
  }
  .meta a { color: var(--accent); text-decoration: none; }
  .meta a:hover { text-decoration: underline; }
  .open-row { margin: 10px 0 8px; display: flex; gap: 6px; flex-wrap: wrap; }

  .item-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .item-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    font-size: 12.5px;
    padding: 8px 10px;
    border-radius: 10px;
    background: var(--surface-2);
    border: 1px solid transparent;
    cursor: pointer;
    transition: all 0.12s;
  }
  .item-row:hover { border-color: var(--accent); background: var(--accent-soft); }
  .item-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
  }
  .item-open {
    color: var(--accent);
    text-decoration: none;
    font-size: 12px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 6px;
    flex-shrink: 0;
  }
  .item-open:hover { background: var(--surface-solid); }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip {
    font-size: 12px;
    padding: 5px 10px;
    border-radius: 999px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    color: var(--text);
    cursor: pointer;
    transition: all 0.12s;
  }
  .chip:hover, .chip.active { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .score {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    color: var(--muted);
  }
  .score.hot { color: var(--hot); font-weight: 700; }

  /* Bottom floating bars (Miro style) */
  .bar-bl {
    left: 14px;
    bottom: 14px;
    padding: 7px 14px;
    border-radius: 999px;
    display: flex;
    align-items: center;
    gap: 14px;
    font-size: 11.5px;
    color: var(--muted);
  }
  .dot {
    display: inline-block;
    width: 9px;
    height: 9px;
    border-radius: 999px;
    margin-right: 5px;
    vertical-align: middle;
  }
  .bar-bc {
    left: 50%;
    bottom: 14px;
    transform: translateX(-50%);
    padding: 6px 14px;
    border-radius: 999px;
    font-size: 12px;
    color: var(--muted);
    max-width: 440px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .bar-bc strong { color: var(--text); font-weight: 600; }
  .bar-br {
    right: 14px;
    bottom: 14px;
    padding: 4px 6px;
    display: flex;
    align-items: center;
    gap: 2px;
  }
  .zoom-pct {
    font-size: 11.5px;
    font-weight: 600;
    color: var(--muted);
    min-width: 42px;
    text-align: center;
    font-variant-numeric: tabular-nums;
  }

  /* Custom subtle scrollbars */
  .story-list::-webkit-scrollbar, .tab-body::-webkit-scrollbar { width: 6px; }
  .story-list::-webkit-scrollbar-track, .tab-body::-webkit-scrollbar-track { background: transparent; }
  .story-list::-webkit-scrollbar-thumb, .tab-body::-webkit-scrollbar-thumb {
    background: var(--border-strong);
    border-radius: 999px;
  }

  /* SVG Miro-style tactile 3D cards & flowing edges */
  @keyframes edgeFlow {
    from { stroke-dashoffset: 24; }
    to   { stroke-dashoffset: 0; }
  }
  #viewport { transition: transform 0.34s cubic-bezier(0.22, 1, 0.36, 1); }
  #viewport.no-anim { transition: none; }

  .edge { fill: none; stroke-opacity: 0.68; transition: opacity 0.18s, stroke 0.18s; }
  .edge.nav { stroke: var(--nav); stroke-width: 2; }
  .edge.dl { stroke: var(--dl); stroke-width: 2.3; stroke-dasharray: 6 4; }
  .edge.dim { opacity: 0.12; }
  .edge.hi {
    stroke: var(--accent);
    stroke-opacity: 1;
    stroke-width: 2.8;
    stroke-dasharray: 7 5;
    animation: edgeFlow 1.05s linear infinite;
  }
  .edge.dl.hi { stroke: var(--dl); }

  .node { cursor: pointer; transition: opacity 0.18s; }
  .node.dim { opacity: 0.18; }
  .node-box {
    rx: 14;
    ry: 14;
    fill: var(--card-fill);
    stroke: var(--card-stroke);
    stroke-width: 1.3;
    filter: url(#card-shadow);
    transition: stroke 0.16s, fill 0.2s, stroke-width 0.16s;
  }
  .node:hover .node-box {
    stroke: var(--accent);
    filter: url(#card-shadow-hover);
  }
  .node.selected .node-box {
    stroke: var(--accent);
    stroke-width: 2.4;
    filter: url(#card-shadow-hover);
  }
  .node-accent { rx: 2.5; ry: 2.5; }
  .node.page .node-accent { fill: var(--page); }
  .node.file .node-accent { fill: var(--file); }
  .node.hot .node-accent { fill: var(--hot); }
  .node-title { font-size: 12.5px; font-weight: 600; fill: var(--text); pointer-events: none; }
  .node-sub { font-size: 10.5px; fill: var(--muted); pointer-events: none; }
  .node-open-btn { fill: var(--open-bg); rx: 7; }
  .open-hit:hover .node-open-btn { fill: var(--open-hover); }
  .file-icon-box { rx: 8; ry: 8; }
  .file-icon-text { font-size: 9.5px; font-weight: 800; fill: #fff; text-anchor: middle; pointer-events: none; letter-spacing: 0.04em; }

  /* Agent replay */
  .node.agent .node-box { stroke: #8b5cf6; stroke-width: 2.8; filter: url(#card-shadow-hover); }
  .node.agent .node-accent { fill: #8b5cf6; }
  .edge.agent {
    stroke: #8b5cf6;
    stroke-opacity: 1;
    stroke-width: 3.2;
    stroke-dasharray: 8 4;
    animation: edgeFlow 0.85s linear infinite;
  }
  /* Agent Chat UI */
  @keyframes msgIn {
    from { opacity: 0; transform: translateY(8px); }
    to   { opacity: 1; transform: translateY(0); }
  }
  .chat-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 6px;
  }
  .chat-head h3 { margin: 0; font-size: 13.5px; letter-spacing: -0.01em; }
  .chat-counter {
    font: 600 11px ui-monospace, SFMono-Regular, Menlo, monospace;
    color: var(--muted);
    background: var(--surface-2);
    padding: 2px 7px;
    border-radius: 999px;
  }
  .agent-controls { display: flex; gap: 5px; margin: 6px 0 8px; }
  .agent-controls button { justify-content: center; font-size: 12px; white-space: nowrap; gap: 4px; padding: 6px 9px; }
  .agent-controls button.primary {
    flex: 1;
    background: linear-gradient(135deg, #4262ff 0%, #8b5cf6 100%);
    box-shadow: 0 4px 14px rgba(99, 102, 241, 0.35);
  }
  .agent-controls button.primary:hover { filter: brightness(1.06); }
  .agent-progress {
    height: 3px;
    border-radius: 999px;
    background: var(--surface-2);
    overflow: hidden;
    margin: 0 0 10px;
  }
  .agent-progress-bar {
    height: 100%;
    width: 0%;
    border-radius: 999px;
    background: linear-gradient(90deg, #4262ff 0%, #8b5cf6 100%);
    transition: width 0.3s ease;
  }
  .chat-feed {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding-bottom: 12px;
  }
  .chat-turn {
    display: flex;
    flex-direction: column;
    gap: 8px;
    cursor: pointer;
    border-radius: 14px;
    padding: 6px;
    transition: background 0.15s;
  }
  .chat-turn.active {
    background: rgba(99, 130, 255, 0.07);
  }
  .msg-user-wrap {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 3px;
    animation: msgIn 0.24s ease-out both;
  }
  .msg-sender {
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.03em;
    color: var(--muted);
    padding: 0 4px;
  }
  .msg-user {
    max-width: 90%;
    background: #3b5bfd;
    color: #ffffff;
    padding: 9px 13px;
    border-radius: 15px 15px 4px 15px;
    font-size: 13px;
    font-weight: 500;
    line-height: 1.4;
    box-shadow: 0 2px 8px rgba(59, 91, 253, 0.22);
  }
  .msg-bot {
    align-self: flex-start;
    width: 100%;
    background: var(--surface-solid);
    border: 1px solid var(--border-strong);
    padding: 11px 13px;
    border-radius: 4px 15px 15px 15px;
    box-shadow: var(--shadow-sm);
    animation: msgIn 0.26s ease-out both;
  }
  [data-theme="dark"] .msg-bot {
    background: #1e2332;
    border-color: rgba(255, 255, 255, 0.13);
  }
  .chat-turn.active .msg-bot {
    border-color: var(--accent);
  }
  .msg-bot-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-bottom: 8px;
  }
  .msg-bot-name {
    font-size: 11.5px;
    font-weight: 700;
    color: var(--text);
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .msg-bot-dot {
    width: 7px;
    height: 7px;
    border-radius: 999px;
    background: var(--accent);
  }
  .msg-body {
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 12.5px;
    line-height: 1.48;
    color: var(--text);
  }
  .msg-lead {
    font-weight: 600;
    color: var(--text);
    margin: 0;
  }
  .msg-item {
    margin: 0;
    padding: 6px 9px;
    border-radius: 9px;
    background: var(--surface-2);
    color: var(--text);
    font-size: 12px;
    line-height: 1.45;
  }
  [data-theme="dark"] .msg-item {
    background: rgba(255, 255, 255, 0.05);
    color: #e2e8f0;
  }
  .msg-item.note {
    background: var(--accent-soft);
    border-left: 3px solid var(--accent);
  }
  .msg-item-tag {
    display: inline-block;
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--accent);
    margin-right: 5px;
  }
  details.msg-tech {
    margin-top: 7px;
    border-top: 1px solid var(--border);
    padding-top: 5px;
  }
  details.msg-tech > summary {
    list-style: none;
    cursor: pointer;
    font-size: 11px;
    color: var(--muted);
    display: inline-flex;
    align-items: center;
    gap: 4px;
    user-select: none;
  }
  details.msg-tech > summary::-webkit-details-marker { display: none; }
  details.msg-tech > summary:hover { color: var(--text); }
  .msg-tool {
    margin-top: 5px;
    font: 11px ui-monospace, SFMono-Regular, Menlo, monospace;
    color: var(--text);
    background: var(--surface-2);
    border-radius: 7px;
    padding: 5px 8px;
    word-break: break-word;
  }
  .msg-thinking {
    align-self: flex-start;
    background: var(--surface-solid);
    border: 1px dashed var(--accent);
    border-radius: 4px 14px 14px 14px;
    padding: 8px 12px;
    font: 600 12px ui-monospace, SFMono-Regular, Menlo, monospace;
    color: var(--text);
    animation: msgIn 0.2s ease-out both;
  }
  .msg-thinking:empty { display: none; }

  /* Collapsible day / category groups in left drawer */
  .left-hint {
    padding: 6px 12px 2px;
    font-size: 11px;
    color: var(--muted);
  }
  details.day-group { margin: 2px 0 6px; }
  details.day-group > summary {
    list-style: none;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 5px 6px;
    border-radius: 7px;
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--muted);
    user-select: none;
  }
  details.day-group > summary::-webkit-details-marker { display: none; }
  details.day-group > summary:hover { background: var(--surface-2); color: var(--text); }
  details.day-group > summary .day-meta {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-weight: 600;
    font-size: 10.5px;
  }
  details.day-group > summary .day-chev { transition: transform 0.15s; font-size: 10px; }
  details.day-group:not([open]) > summary .day-chev { transform: rotate(-90deg); }
  details.day-group .day-items {
    display: flex;
    flex-direction: column;
    gap: 7px;
    padding-top: 4px;
  }
  .kbd { font: 10.5px ui-monospace, Menlo, monospace; border: 1px solid var(--border-strong);
         border-bottom-width: 2px; border-radius: 4px; padding: 0 4px; margin: 0 1px; }

  /* File previews & Lightbox */
  .preview-box {
    margin: 10px 0;
    border-radius: 12px;
    overflow: hidden;
    border: 1px solid var(--border);
    background: var(--surface-2);
  }
  .preview-img {
    display: block;
    width: 100%;
    max-height: 190px;
    object-fit: cover;
    cursor: zoom-in;
    transition: transform 0.18s ease;
  }
  .preview-img:hover { transform: scale(1.02); }
  .preview-caption {
    font-size: 11px;
    color: var(--muted);
    padding: 6px 10px;
    background: var(--surface-solid);
    border-top: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
  }
  .pdf-card {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px;
    margin: 10px 0;
    border-radius: 12px;
    background: var(--pdf-bg);
    border: 1px solid var(--pdf-border);
  }
  .pdf-badge {
    width: 38px;
    height: 44px;
    border-radius: 8px;
    background: #dc2626;
    color: #fff;
    font-weight: 800;
    font-size: 11px;
    display: grid;
    place-items: center;
    flex-shrink: 0;
  }
  dialog#lightbox {
    border: 1px solid var(--border);
    border-radius: 18px;
    background: var(--surface-solid);
    color: var(--text);
    padding: 0;
    max-width: min(92vw, 980px);
    max-height: 90vh;
    overflow: hidden;
    box-shadow: var(--shadow-float);
  }
  dialog#lightbox::backdrop {
    background: rgba(10, 14, 24, 0.55);
    backdrop-filter: blur(6px);
  }
  .lb-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px 16px;
    border-bottom: 1px solid var(--border);
  }
  .lb-title { font-size: 14px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .lb-body { padding: 16px; display: grid; place-items: center; background: var(--surface-2); }
  .lb-body img { max-width: 100%; max-height: 72vh; border-radius: 10px; object-fit: contain; }
  .lb-foot {
    padding: 9px 16px;
    border-top: 1px solid var(--border);
    font-size: 11.5px;
    color: var(--muted);
    display: flex;
    justify-content: space-between;
    gap: 10px;
  }
</style>
</head>
<body>
<div class="board">
  <svg id="svg" role="img" aria-label="Pizarra de historias de navegación">
    <defs>
      <filter id="card-shadow" x="-12%" y="-18%" width="124%" height="150%">
        <feDropShadow dx="0" dy="5" stdDeviation="6" flood-color="#0f172a" flood-opacity="0.10"/>
        <feDropShadow dx="0" dy="1" stdDeviation="2" flood-color="#0f172a" flood-opacity="0.06"/>
      </filter>
      <filter id="card-shadow-hover" x="-14%" y="-20%" width="128%" height="158%">
        <feDropShadow dx="0" dy="10" stdDeviation="12" flood-color="#4262ff" flood-opacity="0.18"/>
        <feDropShadow dx="0" dy="2" stdDeviation="3" flood-color="#0f172a" flood-opacity="0.08"/>
      </filter>
      <marker id="arrow-nav" viewBox="0 -5 10 10" refX="9" refY="0" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M0,-4L10,0L0,4" fill="#94a3b8"></path>
      </marker>
      <marker id="arrow-dl" viewBox="0 -5 10 10" refX="9" refY="0" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M0,-4L10,0L0,4" fill="#f59e0b"></path>
      </marker>
      <clipPath id="thumb-clip">
        <rect x="14" y="11" width="40" height="40" rx="8" ry="8"></rect>
      </clipPath>
    </defs>
    <g id="viewport">
      <g id="edges"></g>
      <g id="nodes"></g>
    </g>
  </svg>
</div>

<!-- Top-Left Island -->
<div class="island bar-tl">
  <div class="logo-dot">O</div>
  <span class="brand-name">Organ</span>
  <div class="divider-v"></div>
  <button id="toggle-left" class="icon-btn on" type="button" title="Mostrar u ocultar lista de historias">☰</button>
  <input id="search" class="search-input" type="search" placeholder="Buscar tema, archivo o sitio…" aria-label="Buscar">
</div>

<!-- Top-Center Island -->
<div class="island bar-tc">
  <div class="seg" role="tablist">
    <button id="btn-story" class="active" type="button" title="Ver solo el recorrido seleccionado">Recorrido</button>
    <button id="btn-all" type="button" title="Ver varios recorridos juntos">Todo</button>
  </div>
  <select id="sort-select" aria-label="Ordenar historias" style="display:none">
    <option value="recent">Más recientes</option>
    <option value="hot">Más activas 🔥</option>
    <option value="downloads">Con descargas 📄</option>
    <option value="size">Más completas</option>
  </select>
  <button id="btn-open-story" class="primary" type="button">Abrir sitios ↗</button>
</div>

<!-- Top-Right Island -->
<div class="island bar-tr">
  <button id="toggle-right" class="icon-btn on" type="button" title="Mostrar u ocultar panel de detalles">◫</button>
  <div class="divider-v"></div>
  <div class="lang-seg" role="group" aria-label="Language">
    <button id="lang-en" type="button" data-set-lang="en">EN</button>
    <button id="lang-es" type="button" data-set-lang="es">ES</button>
  </div>
  <button id="toggle-theme" class="icon-btn" type="button" title="Cambiar entre tema claro y oscuro">🌙</button>
</div>

<!-- Left Floating Drawer: Stories -->
<aside class="island drawer-left" id="drawer-left" aria-label="Historial">
  <div class="drawer-head">
    <div class="seg seg-sm" id="left-mode">
      <button class="active" data-mode="sessions" type="button" title="Tus recorridos conectados, agrupados por día">Historias</button>
      <button data-mode="files" type="button" title="Archivos descargados y de dónde vinieron">Archivos</button>
      <button data-mode="loops" type="button" id="left-mode-loops" title="Pestañas cerradas y guardadas para retomar luego" hidden>Guardadas</button>
    </div>
    <span id="story-count" class="count-pill">0</span>
  </div>
  <div id="left-hint" class="left-hint">Recorridos agrupados por día</div>
  <div class="story-list" id="story-list"></div>
</aside>

<!-- Right Floating Drawer: Tabbed Details -->
<aside class="island drawer-right" id="drawer-right" aria-label="Detalles">
  <div class="tabs">
    <button class="active" data-tab="details" type="button">Detalles</button>
    <button data-tab="hot" type="button" title="Páginas clave">Clave</button>
    <button data-tab="sources" type="button">Fuentes</button>
    <button data-tab="agent" type="button" id="tab-btn-agent" hidden>🤖 Agente</button>
  </div>
  <div class="tab-body">
    <div id="tab-details" class="tab-pane active">
      <div id="inspector">
        <p class="meta">Haz clic en cualquier tarjeta del lienzo para ver su recorrido y abrir el sitio.</p>
      </div>
    </div>
    <div id="tab-hot" class="tab-pane">
      <div class="section-label">Páginas más conectadas</div>
      <ul class="item-list" id="hot-nodes"></ul>
    </div>
    <div id="tab-agent" class="tab-pane">
      <div id="agent-panel"></div>
    </div>
    <div id="tab-sources" class="tab-pane">
      <div class="section-label">Fuentes de esta vista</div>
      <div class="chips" id="story-sources-chips"></div>
      <div class="section-label">Sitios que más conectas</div>
      <ul class="item-list" id="domains"></ul>
    </div>
  </div>
</aside>

<!-- Bottom-Left Legend -->
<div class="island bar-bl">
  <span><i class="dot" style="background:var(--page)"></i>Página</span>
  <span><i class="dot" style="background:var(--hot)"></i>Destacada</span>
  <span><i class="dot" style="background:var(--file);border-radius:3px"></i>Archivo</span>
</div>

<!-- Bottom-Center Active Story Pill -->
<div class="island bar-bc" id="story-pill">
  <strong id="pill-title">Organ</strong> · <span id="pill-sub">Doble clic para abrir</span>
</div>

<!-- Bottom-Right Miro Zoom Controls -->
<div class="island bar-br">
  <button id="zoom-out" class="icon-btn" type="button" title="Alejar">−</button>
  <span id="zoom-pct" class="zoom-pct">100%</span>
  <button id="zoom-in" class="icon-btn" type="button" title="Acercar">+</button>
  <div class="divider-v"></div>
  <button id="zoom-fit" class="icon-btn" type="button" title="Ajustar al lienzo">⊡</button>
</div>

<!-- Image Lightbox -->
<dialog id="lightbox" aria-label="Vista previa de imagen">
  <div class="lb-head">
    <span class="lb-title" id="lb-title"></span>
    <div style="display:flex;gap:6px">
      <a id="lb-open" class="btn-link primary" href="#" target="_blank" rel="noopener noreferrer">Abrir archivo ↗</a>
      <button id="lb-close" type="button">Cerrar ✕</button>
    </div>
  </div>
  <div class="lb-body">
    <img id="lb-img" alt="">
  </div>
  <div class="lb-foot">
    <span id="lb-path" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap"></span>
    <span id="lb-time"></span>
  </div>
</dialog>

<script id="graph-data" type="application/json">__GRAPH_JSON__</script>
<script>
(() => {
  // The page as the server sent it, before this script touches it: switching EN / ES re-runs the page
  // from this copy instead of asking the bridge to rebuild it (that can take seconds on a big graph).
  const PRISTINE = window.__organPristine || (window.__organPristine = "<!DOCTYPE html>\\n" + document.documentElement.outerHTML);
  // English by default; user can switch EN / ES anytime (saved in localStorage + ?lang=en|es).
  const urlLang = new URLSearchParams(location.search).get("lang");
  let savedLang = "";
  try { savedLang = localStorage.getItem("organ_lang") || ""; } catch {}
  const LANG = (urlLang === "es" || urlLang === "en")
    ? urlLang
    : (savedLang === "es" || savedLang === "en" ? savedLang : "en");
  const L = (es, en) => LANG === "es" ? es : en;
  document.documentElement.lang = LANG;
  document.querySelectorAll("[data-set-lang]").forEach(btn => {
    const target = btn.getAttribute("data-set-lang");
    btn.classList.toggle("active", target === LANG);
    btn.addEventListener("click", () => {
      if (target === LANG) return;
      try { localStorage.setItem("organ_lang", target); } catch {}
      const u = new URL(location.href);
      u.searchParams.set("lang", target);
      try {
        history.replaceState(null, "", u.toString());
        const html = PRISTINE;
        document.open(); document.write(html); document.close();
      } catch { location.href = u.toString(); }
    });
  });
  if (LANG === "en") {
    // Static markup is written in Spanish; swap visible text, titles and placeholders for English.
    const EN = {
      "Pizarra de historias de navegación": "Board of browsing stories",
      "Mostrar u ocultar lista de historias": "Show or hide the list", "Buscar tema, archivo o sitio…": "Search topic, file or site…",
      "Buscar": "Search", "Recorrido": "Trail", "Todo": "All",
      "Ver solo el recorrido seleccionado": "View only the selected trail",
      "Ver varios recorridos juntos": "View multiple trails together",
      "Ordenar historias": "Sort stories",
      "Abrir sitios ↗": "Open sites ↗", "Mostrar u ocultar panel de detalles": "Show or hide details",
      "Cambiar entre tema claro y oscuro": "Toggle light / dark theme", "Historial": "History",
      "Tus recorridos conectados, agrupados por día": "Your connected browsing stories, grouped by day",
      "Historias": "Stories", "Archivos descargados y de dónde vinieron": "Downloaded files and where they came from",
      "Archivos": "Files", "Guardadas": "Saved",
      "Pestañas cerradas y guardadas para retomar luego": "Tabs saved and closed to pick up later",
      "Recorridos agrupados por día": "Stories grouped by day",
      "Detalles": "Details", "Páginas clave": "Key pages", "Clave": "Key", "Fuentes": "Sources", "🤖 Agente": "🤖 Agent",
      "Haz clic en cualquier tarjeta del lienzo para ver su recorrido y abrir el sitio.": "Click any card on the canvas to see its trail and open the site.",
      "Páginas más conectadas": "Most connected pages", "Fuentes de esta vista": "Sources in this view",
      "Sitios que más conectas": "Sites you connect the most", "Página": "Page", "Destacada": "Key page", "Archivo": "File",
      "Atajos de teclado": "Keyboard shortcuts", "centrar": "center", "historias": "stories", "buscar": "search", "limpiar": "clear",
      "Doble clic para abrir": "Double-click to open", "Alejar": "Zoom out", "Acercar": "Zoom in", "Ajustar al lienzo": "Fit to canvas",
      "Vista previa de imagen": "Image preview", "Abrir archivo ↗": "Open file ↗", "Cerrar ✕": "Close ✕",
    };
    const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      const k = n.nodeValue.trim();
      if (EN[k]) n.nodeValue = n.nodeValue.replace(k, EN[k]);
    }
    document.querySelectorAll("[title],[placeholder],[aria-label]").forEach(el => {
      for (const a of ["title", "placeholder", "aria-label"]) {
        const v = el.getAttribute(a);
        if (v && EN[v]) el.setAttribute(a, EN[v]);
      }
    });
  }
  // Loop ages come from the graph in English ("5 days"); translate the units for Spanish.
  const age = t => LANG === "es" ? String(t || "").replace("hours", "horas").replace("hour", "hora").replace("days", "días").replace("day", "día") : t;
  const data = JSON.parse(document.getElementById("graph-data").textContent);
  const root = document.documentElement;
  const svg = document.getElementById("svg");
  const viewport = document.getElementById("viewport");
  const edgesLayer = document.getElementById("edges");
  const nodesLayer = document.getElementById("nodes");
  const storyListEl = document.getElementById("story-list");
  const storyCountEl = document.getElementById("story-count");
  const inspectorEl = document.getElementById("inspector");
  const hotNodesEl = document.getElementById("hot-nodes");
  const domainsEl = document.getElementById("domains");
  const sourcesChipsEl = document.getElementById("story-sources-chips");
  const pillTitleEl = document.getElementById("pill-title");
  const pillSubEl = document.getElementById("pill-sub");
  const searchInput = document.getElementById("search");
  const sortSelect = document.getElementById("sort-select");
  const openStoryBtn = document.getElementById("btn-open-story");
  const zoomPctEl = document.getElementById("zoom-pct");
  const themeBtn = document.getElementById("toggle-theme");
  const drawerLeft = document.getElementById("drawer-left");
  const drawerRight = document.getElementById("drawer-right");
  const toggleLeftBtn = document.getElementById("toggle-left");
  const toggleRightBtn = document.getElementById("toggle-right");
  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lb-img");
  const lbTitle = document.getElementById("lb-title");
  const lbPath = document.getElementById("lb-path");
  const lbTime = document.getElementById("lb-time");
  const lbOpen = document.getElementById("lb-open");

  const NS = "http://www.w3.org/2000/svg";
  const CARD_W = 230;
  const CARD_H = 62;
  const MAX_LAYERS = 60;      // longest chain laid out left-to-right
  const COLS_PER_ROW = 6;     // then it wraps to a new band below

  const FILE_STYLES = {
    pdf:     { label: "PDF", color: "#dc2626" },
    image:   { label: "IMG", color: "#0891b2" },
    archive: { label: "ZIP", color: "#d97706" },
    doc:     { label: "DOC", color: "#2563eb" },
    other:   { label: "FILE", color: "#475569" },
  };
  const DOMAIN_COLORS = ["#4262ff", "#0ea5e9", "#8b5cf6", "#ec4899", "#10b981", "#f59e0b", "#ef4444", "#14b8a6"];

  const svgEl = (tag, attrs = {}) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const esc = s => String(s || "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const clip = (s, n) => {
    s = String(s || "").trim();
    return s.length <= n ? s : s.slice(0, n - 1) + "…";
  };
  // pages saved without a title would show their raw URL as the heading: build a readable one from the address
  const niceTitle = n => {
    const t = String(n.title || "").trim(), u = String(n.url || "");
    if (n.kind !== "page" || !(/^https?:\\/\\//i.test(t) || (u && t === u))) return t;
    try {
      const p = new URL(u || t);
      const host = p.hostname.replace(/^www\\./, "");
      const segs = p.pathname.split("/").filter(x => x && !/^\\d+$/.test(x) && !/^[0-9a-f-]{16,}$/i.test(x));
      let last = "";
      try { last = decodeURIComponent(segs[segs.length - 1] || ""); } catch { last = segs[segs.length - 1] || ""; }
      last = last.replace(/[-_+]+/g, " ").replace(/\\.\\w{2,4}$/, "").trim();
      const isAuth = /login|signin|sign-in|sso|oauth|authoriz|identity/i.test(p.hostname + p.pathname);
      const what = isAuth ? L("Inicio de sesión", "Sign in") : (last ? last.charAt(0).toUpperCase() + last.slice(1) : "");
      return clip(what ? `${what} · ${host}` : host, 60);
    } catch { return clip(t, 60); }
  };
  const openUrl = url => {
    if (url && /^https?:\\/\\//i.test(url)) window.open(url, "_blank", "noopener,noreferrer");
  };
  const domainColor = dom => {
    let h = 0;
    for (const ch of String(dom || "")) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return DOMAIN_COLORS[h % DOMAIN_COLORS.length];
  };

  // Theme switcher (Light / Dark)
  function setTheme(theme) {
    root.setAttribute("data-theme", theme);
    themeBtn.textContent = theme === "dark" ? "☀️" : "🌙";
    themeBtn.title = theme === "dark" ? L("Cambiar a tema claro", "Switch to light theme") : L("Cambiar a tema oscuro", "Switch to dark theme");
    try { localStorage.setItem("browsergraph_theme", theme); } catch {}
  }
  let savedTheme = "light";
  try { savedTheme = localStorage.getItem("browsergraph_theme") || "light"; } catch {}
  setTheme(savedTheme);
  themeBtn.addEventListener("click", () => {
    setTheme(root.getAttribute("data-theme") === "dark" ? "light" : "dark");
  });

  // Drawers toggle
  toggleLeftBtn.addEventListener("click", () => {
    const collapsed = drawerLeft.classList.toggle("collapsed");
    toggleLeftBtn.classList.toggle("on", !collapsed);
  });
  toggleRightBtn.addEventListener("click", () => {
    const collapsed = drawerRight.classList.toggle("collapsed");
    toggleRightBtn.classList.toggle("on", !collapsed);
  });

  // Right drawer tabs
  function switchTab(name) {
    document.querySelectorAll(".tabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".tab-pane").forEach(p => p.classList.toggle("active", p.id === `tab-${name}`));
  }
  document.querySelectorAll(".tabs button").forEach(b => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });

  // Lightbox
  function openLightbox(n) {
    if (!n || !n.file_uri) return;
    lbTitle.textContent = n.title || "";
    lbImg.src = n.file_uri;
    lbImg.alt = n.title || "";
    lbPath.textContent = n.path || "";
    lbTime.textContent = n.timestamp || "";
    lbOpen.href = n.file_uri;
    if (typeof lightbox.showModal === "function") lightbox.showModal();
  }
  document.getElementById("lb-close").addEventListener("click", () => lightbox.close());
  lightbox.addEventListener("click", ev => { if (ev.target === lightbox) lightbox.close(); });

  // Index nodes & adjacency
  const nodeById = new Map();
  const incoming = new Map();
  const outgoing = new Map();
  const undirected = new Map();

  for (const n of data.nodes) {
    n.title = niceTitle(n);
    nodeById.set(n.id, n);
    incoming.set(n.id, []);
    outgoing.set(n.id, []);
    undirected.set(n.id, new Set());
  }
  const allEdges = data.edges.filter(e => nodeById.has(e.source) && nodeById.has(e.target));
  for (const e of allEdges) {
    outgoing.get(e.source).push(e);
    incoming.get(e.target).push(e);
    undirected.get(e.source).add(e.target);
    undirected.get(e.target).add(e.source);
  }

  const isHot = n => n.kind === "page" && ((n.heat || 0) >= 4 || (n.degree || 0) >= 3);

  // Build Stories from connected components
  const visited = new Set();
  const stories = [];
  let storySeq = 1;

  for (const n of data.nodes) {
    if (visited.has(n.id)) continue;
    const compIds = [];
    const queue = [n.id];
    visited.add(n.id);
    while (queue.length) {
      const cur = queue.shift();
      compIds.push(cur);
      for (const nb of undirected.get(cur) || []) {
        if (!visited.has(nb)) { visited.add(nb); queue.push(nb); }
      }
    }
    // A page opened on its own (new tab, typed URL, a link from another app) has no edge. The loose pages of
    // one browsing session become ONE separate story ("opened directly"), never mixed into a real trail.
    let loose = false;
    if (compIds.length === 1 && !(undirected.get(n.id) || new Set()).size) {
      loose = true;
      if (n.story) {
        for (const m of data.nodes) {
          if (m.story === n.story && !visited.has(m.id) && !(undirected.get(m.id) || new Set()).size) {
            visited.add(m.id);
            compIds.push(m.id);
          }
        }
      }
    }
    const compSet = new Set(compIds);
    const compNodes = compIds.map(id => nodeById.get(id));
    const compEdges = allEdges.filter(e => compSet.has(e.source) && compSet.has(e.target));
    if (!compEdges.length && !loose) continue;

    const files = compNodes.filter(x => x.kind === "file");
    const pages = compNodes.filter(x => x.kind === "page");
    const sources = [...new Set(pages.map(p => p.domain).filter(Boolean))];
    const maxTs = Math.max(...compNodes.map(x => x.ts || 0), ...compEdges.map(e => e.ts || 0));
    const maxHeat = Math.max(...compNodes.map(x => x.heat || 0));
    const hotNode = [...pages].sort((a, b) => (b.heat || 0) - (a.heat || 0) || (b.ts || 0) - (a.ts || 0))[0] || compNodes[0];

    const tsList = compNodes.map(x => x.ts || 0).filter(Boolean);
    const minTs = tsList.length ? Math.min(...tsList) : 0;
    const searchNode = pages.find(p => (p.title || "").startsWith("🔍"));
    let title = searchNode ? searchNode.title : (hotNode ? hotNode.title : `${L("Sesión", "Session")} #${storySeq}`);
    if (!searchNode && !pages.length && files.length) title = files[0].title;
    if (loose) title = L("Abiertas directamente", "Opened directly") + ` · ${pages.length}`;

    stories.push({
      id: `story-${storySeq++}`,
      title,
      nodes: compNodes,
      nodeSet: compSet,
      edges: compEdges,
      pages,
      files,
      sources,
      hotNode,
      maxTs,
      minTs,
      maxHeat,
      searchBlob: compNodes.map(x => `${x.title} ${x.url || ""} ${x.path || ""} ${x.domain || ""}`).join(" ").toLowerCase(),
      hidden: Math.max(0, ...compNodes.map(x => x.story_hidden_pages || 0)),
    });
  }

  let viewMode = "story";
  let activeStoryId = null;
  let selectedNodeId = null;
  let activeDomainFilter = "";
  let agentKeep = null;   // Set of node ids lit up by the agent replay

  function getFilteredStories() {
    const q = searchInput.value.trim().toLowerCase();
    const dom = activeDomainFilter.toLowerCase();
    const list = stories.filter(s => {
      if (dom && !s.sources.some(d => d.toLowerCase() === dom)) return false;
      if (q && !s.searchBlob.includes(q)) return false;
      return true;
    });
    const sortBy = sortSelect.value;
    list.sort((a, b) => {
      if (sortBy === "hot") return (b.maxHeat - a.maxHeat) || (b.nodes.length - a.nodes.length);
      if (sortBy === "downloads") return (b.files.length - a.files.length) || (b.maxTs - a.maxTs);
      if (sortBy === "size") return (b.nodes.length - a.nodes.length) || (b.maxTs - a.maxTs);
      return (b.maxTs - a.maxTs) || (b.maxHeat - a.maxHeat);
    });
    return list;
  }

  function layoutStory(story, offsetY = 0) {
    const nodes = story.nodes;
    const edges = story.edges;
    const inDeg = new Map(nodes.map(n => [n.id, 0]));
    const outAdj = new Map(nodes.map(n => [n.id, []]));
    for (const e of edges) {
      inDeg.set(e.target, (inDeg.get(e.target) || 0) + 1);
      outAdj.get(e.source).push(e.target);
    }

    const layer = new Map();
    const roots = nodes.filter(n => (inDeg.get(n.id) || 0) === 0);
    const startNodes = roots.length ? roots : [story.hotNode || nodes[0]];
    const q = [];
    for (const r of startNodes) { layer.set(r.id, 0); q.push(r.id); }
    let guard = 0;
    while (q.length && guard++ < nodes.length * 8) {
      const u = q.shift();
      const du = layer.get(u) || 0;
      for (const v of outAdj.get(u) || []) {
        const nextD = Math.min(du + 1, MAX_LAYERS);
        if (!layer.has(v) || (layer.get(v) < nextD && nextD <= MAX_LAYERS)) {
          layer.set(v, nextD);
          q.push(v);
        }
      }
    }
    for (const n of nodes) { if (!layer.has(n.id)) layer.set(n.id, 0); }
    const maxPageLayer = Math.max(0, ...nodes.filter(n => n.kind === "page").map(n => layer.get(n.id) || 0));
    for (const f of story.files) {
      layer.set(f.id, Math.max(layer.get(f.id) || 1, Math.min(maxPageLayer + 1, MAX_LAYERS + 1)));
    }

    const cols = new Map();
    for (const n of nodes) {
      const c = layer.get(n.id) || 0;
      if (!cols.has(c)) cols.set(c, []);
      cols.get(c).push(n);
    }

    const colKeys = [...cols.keys()].sort((a, b) => a - b);
    const colGap = CARD_W + 84;
    const rowGap = CARD_H + 28;

    // Long sessions wrap like text: after COLS_PER_ROW columns the chain continues in a new
    // band below, instead of piling every remaining card into one tall column.
    const bandRows = [];
    colKeys.forEach((ck, ci) => {
      const b = Math.floor(ci / COLS_PER_ROW);
      bandRows[b] = Math.max(bandRows[b] || 0, cols.get(ck).length);
    });
    const bandTop = [];
    let acc = 0;
    for (let b = 0; b < bandRows.length; b++) { bandTop[b] = acc; acc += bandRows[b] * rowGap + 72; }
    colKeys.forEach((ck, ci) => {
      const list = cols.get(ck);
      list.sort((a, b) => (b.heat || 0) - (a.heat || 0) || (a.ts || 0) - (b.ts || 0));
      const band = Math.floor(ci / COLS_PER_ROW);
      const offset = (bandRows[band] - list.length) * rowGap / 2;
      list.forEach((n, ri) => {
        n.x = 40 + (ci % COLS_PER_ROW) * colGap;
        n.y = offsetY + bandTop[band] + offset + ri * rowGap;
      });
    });

    const minY = Math.min(...nodes.map(n => n.y));
    const maxY = Math.max(...nodes.map(n => n.y + CARD_H));
    for (const n of nodes) n.y = n.y - minY + offsetY;
    return (maxY - minY) + 84;
  }

  // Pan & Zoom
  let panX = 0, panY = 0, scale = 1;
  let panning = false, panStart = { x: 0, y: 0 };
  let currentNodes = [];
  let currentEdges = [];
  let currentActiveStory = null;
  let nodeEls = new Map();
  let edgeEls = [];

  function applyTransform(instant = false) {
    viewport.classList.toggle("no-anim", instant);
    viewport.setAttribute("transform", `translate(${panX},${panY}) scale(${scale})`);
    zoomPctEl.textContent = `${Math.round(scale * 100)}%`;
  }
  function fitView() {
    if (!currentNodes.length) return;
    const leftPad = drawerLeft.classList.contains("collapsed") ? 40 : 320;
    const rightPad = drawerRight.classList.contains("collapsed") ? 40 : 340;
    const topPad = 90;
    const botPad = 76;
    const availW = Math.max(window.innerWidth - leftPad - rightPad, 280);
    const availH = Math.max(window.innerHeight - topPad - botPad, 220);

    const minX = Math.min(...currentNodes.map(n => n.x)) - 20;
    const maxX = Math.max(...currentNodes.map(n => n.x + CARD_W)) + 20;
    const minY = Math.min(...currentNodes.map(n => n.y)) - 20;
    const maxY = Math.max(...currentNodes.map(n => n.y + CARD_H)) + 20;

    const s = Math.min(availW / Math.max(maxX - minX, 1), availH / Math.max(maxY - minY, 1), 1.22);
    scale = Math.max(0.1, s * 0.94);
    panX = leftPad + (availW - (maxX - minX) * scale) / 2 - minX * scale;
    panY = topPad + (availH - (maxY - minY) * scale) / 2 - minY * scale;
    applyTransform();
  }
  function zoomBy(factor) {
    const cx = window.innerWidth / 2;
    const cy = window.innerHeight / 2;
    const next = Math.max(0.06, Math.min(3.0, scale * factor));
    const ratio = next / scale;
    panX = cx - (cx - panX) * ratio;
    panY = cy - (cy - panY) * ratio;
    scale = next;
    applyTransform();
  }

  // Center one card without losing the current zoom (never below a readable 85%).
  function focusNode(id) {
    const n = nodeById.get(id);
    if (!n || n.x === undefined || !nodeEls.has(id)) return;
    const leftPad = drawerLeft.classList.contains("collapsed") ? 40 : 320;
    const rightPad = drawerRight.classList.contains("collapsed") ? 40 : 340;
    scale = Math.max(scale, 0.85);
    const cx = leftPad + (window.innerWidth - leftPad - rightPad) / 2;
    const cy = 90 + (window.innerHeight - 90 - 76) / 2;
    panX = cx - (n.x + CARD_W / 2) * scale;
    panY = cy - (n.y + CARD_H / 2) * scale;
    applyTransform();
  }

  // Fit the view to a subset of cards (used by the agent replay).
  function fitNodes(ids) {
    const saved = currentNodes;
    const subset = currentNodes.filter(n => ids.has(n.id));
    if (!subset.length) return;
    currentNodes = subset;
    fitView();
    scale = Math.min(scale, 1.18);
    currentNodes = saved;
    applyTransform();
  }

  function renderCanvas() {
    edgesLayer.innerHTML = "";
    nodesLayer.innerHTML = "";
    nodeEls = new Map();
    edgeEls = [];

    const filtered = getFilteredStories();
    if (!filtered.length) {
      currentNodes = [];
      currentEdges = [];
      currentActiveStory = null;
      pillTitleEl.textContent = L("Sin coincidencias", "No matches");
      pillSubEl.textContent = L("Prueba con otra búsqueda", "Try another search");
      sourcesChipsEl.innerHTML = `<span class="meta">${L("Sin fuentes", "No sources")}</span>`;
      return;
    }

    let shownStories = [];
    if (viewMode === "story") {
      const active = filtered.find(s => s.id === activeStoryId) || filtered[0];
      activeStoryId = active.id;
      currentActiveStory = active;
      shownStories = [active];
      layoutStory(active, 30);

      pillTitleEl.textContent = clip(active.title, 44);
      pillSubEl.textContent = `${active.pages.length} ${L("págs", "pages")} · ${active.files.length} ${L("archivos", "files")}`;
      const nOpen = Math.min(active.pages.length, 6);
      openStoryBtn.style.display = "";
      openStoryBtn.textContent = L(`Abrir ${nOpen} sitio${nOpen === 1 ? "" : "s"} ↗`, `Open ${nOpen} site${nOpen === 1 ? "" : "s"} ↗`);
    } else {
      currentActiveStory = null;
      shownStories = filtered.slice(0, 8);
      let y = 30;
      for (const s of shownStories) y += layoutStory(s, y);
      pillTitleEl.textContent = `${L("Mapa general", "Overview")} (${shownStories.length} ${L("historias", "stories")})`;
      pillSubEl.textContent = L("Haz clic en una historia para aislarla", "Click a story to isolate it");
      openStoryBtn.style.display = "none";
    }

    currentNodes = shownStories.flatMap(s => s.nodes);
    currentEdges = shownStories.flatMap(s => s.edges);

    const viewSources = [...new Set(shownStories.flatMap(s => s.sources))];
    sourcesChipsEl.innerHTML = viewSources.length
      ? viewSources.slice(0, 16).map(d =>
          `<span class="chip${activeDomainFilter === d ? " active" : ""}" data-domain="${esc(d)}">${esc(d)}</span>`
        ).join("")
      : `<span class="meta">${L("Sin fuentes", "No sources")}</span>`;
    sourcesChipsEl.querySelectorAll(".chip").forEach(ch => {
      ch.addEventListener("click", () => {
        const d = ch.getAttribute("data-domain");
        activeDomainFilter = activeDomainFilter === d ? "" : d;
        refreshAll();
      });
    });

    // Draw smooth curved edges
    for (const e of currentEdges) {
      const a = nodeById.get(e.source);
      const b = nodeById.get(e.target);
      const isDl = e.kind === "DOWNLOADED";
      const x1 = a.x + CARD_W;
      const y1 = a.y + CARD_H / 2;
      const x2 = b.x;
      const y2 = b.y + CARD_H / 2;
      const dx = Math.max(48, Math.abs(x2 - x1) * 0.45);
      const wrapsDown = x2 < x1 && b.y > a.y + CARD_H;
      const d = x2 >= x1
        ? `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
        : wrapsDown
          ? `M ${a.x + CARD_W / 2} ${a.y + CARD_H} C ${a.x + CARD_W / 2} ${a.y + CARD_H + 70}, ${b.x + CARD_W / 2} ${b.y - 70}, ${b.x + CARD_W / 2} ${b.y}`
          : `M ${a.x + CARD_W / 2} ${a.y} C ${a.x + CARD_W / 2} ${a.y - 58}, ${b.x + CARD_W / 2} ${b.y - 58}, ${b.x + CARD_W / 2} ${b.y}`;
      const path = svgEl("path", {
        d,
        class: `edge ${isDl ? "dl" : "nav"}`,
        "marker-end": isDl ? "url(#arrow-dl)" : "url(#arrow-nav)",
      });
      edgesLayer.appendChild(path);
      edgeEls.push({ e, path });
    }

    // Draw Miro-style cards
    for (const n of currentNodes) {
      const hot = isHot(n);
      const cls = `node ${n.kind}${hot ? " hot" : ""}`;
      const g = svgEl("g", { class: cls, transform: `translate(${n.x},${n.y})`, tabindex: "0" });

      g.appendChild(svgEl("rect", { class: "node-box", width: CARD_W, height: CARD_H }));
      g.appendChild(svgEl("rect", { class: "node-accent", x: 5, y: 12, width: 4, height: CARD_H - 24 }));

      let textX = 56;
      let maxChars = 19;

      if (n.kind === "file") {
        const fk = n.file_kind || "other";
        const fs = FILE_STYLES[fk] || FILE_STYLES.other;
        if (fk === "image" && n.exists && n.file_uri) {
          g.appendChild(svgEl("rect", { class: "file-icon-box", x: 14, y: 11, width: 40, height: 40, fill: fs.color }));
          const imgEl = svgEl("image", {
            x: 14, y: 11, width: 40, height: 40,
            href: n.file_uri,
            preserveAspectRatio: "xMidYMid slice",
            "clip-path": "url(#thumb-clip)",
          });
          imgEl.addEventListener("click", ev => {
            ev.stopPropagation();
            selectNode(n.id);
            openLightbox(n);
          });
          g.appendChild(imgEl);
        } else {
          g.appendChild(svgEl("rect", { class: "file-icon-box", x: 14, y: 13, width: 36, height: 36, fill: fs.color }));
          const badge = svgEl("text", { class: "file-icon-text", x: 32, y: 34 });
          badge.textContent = fs.label;
          g.appendChild(badge);
        }
        textX = 62;
        maxChars = 18;
      } else {
        // Friendly colored source initial badge (like a crisp favicon dot)
        const initial = (n.domain || "?")[0].toUpperCase();
        const col = hot ? "#f97316" : domainColor(n.domain);
        g.appendChild(svgEl("circle", { cx: 31, cy: 31, r: 15, fill: col, "fill-opacity": "0.14" }));
        const letter = svgEl("text", {
          x: 31, y: 35, "text-anchor": "middle", fill: col,
          "font-size": "13px", "font-weight": "700", "pointer-events": "none",
        });
        letter.textContent = hot ? "🔥" : initial;
        g.appendChild(letter);
        textX = 54;
        maxChars = 19;
      }

      const titleText = svgEl("text", { class: "node-title", x: textX, y: 27 });
      titleText.textContent = clip(n.title, maxChars);
      g.appendChild(titleText);

      const subText = svgEl("text", { class: "node-sub", x: textX, y: 45 });
      subText.textContent = clip(n.kind === "file" ? (n.mime_type || n.file_kind || "archivo") : (n.domain || ""), maxChars + 2);
      g.appendChild(subText);

      if (n.kind === "page" && n.url) {
        const openBtn = svgEl("g", { class: "open-hit" });
        openBtn.appendChild(svgEl("rect", { class: "node-open-btn", x: CARD_W - 32, y: 18, width: 23, height: 25 }));
        const arrow = svgEl("text", { x: CARD_W - 25, y: 35, fill: "var(--accent)", "font-size": "13px", "font-weight": "700", "pointer-events": "none" });
        arrow.textContent = "↗";
        openBtn.appendChild(arrow);
        openBtn.addEventListener("click", ev => { ev.stopPropagation(); openUrl(n.url); });
        g.appendChild(openBtn);
      }

      const tip = svgEl("title");
      tip.textContent = `${n.title}\\n${n.url || n.path || ""}`;
      g.appendChild(tip);

      g.addEventListener("click", ev => { ev.stopPropagation(); selectNode(n.id); });
      g.addEventListener("dblclick", ev => {
        ev.stopPropagation();
        if (n.kind === "page") openUrl(n.url);
        else if (n.kind === "file" && n.file_kind === "image" && n.exists && n.file_uri) openLightbox(n);
      });

      nodesLayer.appendChild(g);
      nodeEls.set(n.id, g);
    }

    applyHighlight();
    fitView();
  }

  function applyHighlight() {
    for (const g of nodeEls.values()) g.classList.remove("agent");
    for (const { path } of edgeEls) path.classList.remove("agent");
    if ((!selectedNodeId || !nodeEls.has(selectedNodeId)) && agentKeep && agentKeep.size) {
      for (const [id, g] of nodeEls.entries()) {
        g.classList.remove("selected");
        g.classList.toggle("agent", agentKeep.has(id));
        g.classList.toggle("dim", !agentKeep.has(id));
      }
      for (const { e, path } of edgeEls) {
        const on = agentKeep.has(e.source) && agentKeep.has(e.target);
        path.classList.remove("hi");
        path.classList.toggle("agent", on);
        path.classList.toggle("dim", !on);
      }
      return;
    }
    if (!selectedNodeId || !nodeEls.has(selectedNodeId)) {
      for (const g of nodeEls.values()) g.classList.remove("dim", "selected");
      for (const { path } of edgeEls) path.classList.remove("dim", "hi");
      return;
    }
    const keepNodes = new Set([selectedNodeId]);
    const keepEdges = new Set();
    const walk = (dirMap, key) => {
      let frontier = [selectedNodeId];
      const seen = new Set([selectedNodeId]);
      for (let step = 0; step < 3 && frontier.length; step++) {
        const next = [];
        for (const id of frontier) {
          for (const e of dirMap.get(id) || []) {
            if (!nodeEls.has(e.source) || !nodeEls.has(e.target)) continue;
            keepEdges.add(e);
            const nb = e[key];
            keepNodes.add(nb);
            if (!seen.has(nb)) { seen.add(nb); next.push(nb); }
          }
        }
        frontier = next;
      }
    };
    walk(incoming, "source");
    walk(outgoing, "target");

    for (const [id, g] of nodeEls.entries()) {
      g.classList.toggle("selected", id === selectedNodeId);
      g.classList.toggle("dim", !keepNodes.has(id));
    }
    for (const { e, path } of edgeEls) {
      const inSet = keepEdges.has(e);
      path.classList.toggle("dim", !inSet);
      path.classList.toggle("hi", inSet);
    }
  }

  function selectNode(id, opts = {}) {
    selectedNodeId = id;
    agentKeep = null;
    const n = nodeById.get(id);
    if (!n) return;

    if (!nodeEls.has(id)) {
      const owner = stories.find(s => s.nodeSet.has(id));
      if (owner) {
        activeStoryId = owner.id;
        viewMode = "story";
        document.getElementById("btn-story").classList.add("active");
        document.getElementById("btn-all").classList.remove("active");
        renderStoryList();
        renderCanvas();
      }
    }
    applyHighlight();
    if (opts.focus) focusNode(id);
    switchTab("details");
    if (drawerRight.classList.contains("collapsed")) {
      drawerRight.classList.remove("collapsed");
      toggleRightBtn.classList.add("on");
    }

    const prev = [...new Map((incoming.get(id) || []).map(e => [e.source, nodeById.get(e.source)])).values()];
    const next = [...new Map((outgoing.get(id) || []).map(e => [e.target, nodeById.get(e.target)])).values()];

    const kindBadge = n.kind === "file"
      ? L("Archivo descargado", "Downloaded file")
      : (isHot(n) ? L("🔥 Página destacada", "🔥 Key page") : L("Página web", "Web page"));

    let html = `<div class="section-label">${kindBadge}</div>`;
    html += `<p class="detail-title">${esc(n.title)}</p>`;

    if (n.kind === "file") {
      const fk = n.file_kind || "other";
      if (fk === "image" && n.exists && n.file_uri) {
        html += `
          <div class="preview-box">
            <img id="insp-thumb" class="preview-img" src="${esc(n.file_uri)}" alt="${esc(n.title)}">
            <div class="preview-caption"><span>${L("Vista previa", "Preview")}</span><span>${L("Clic para expandir ⤢", "Click to expand ⤢")}</span></div>
          </div>`;
      } else if (fk === "pdf") {
        html += `
          <div class="pdf-card">
            <div class="pdf-badge">PDF</div>
            <div style="min-width:0;flex:1">
              <div style="font-size:12.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(n.title)}</div>
              <div class="meta" style="margin:2px 0 0">${n.exists ? L("Documento PDF local", "Local PDF document") : L("Archivo de demo / no encontrado", "Demo file / not found")}</div>
            </div>
          </div>`;
      }
      if (n.exists && n.file_uri) {
        const label = fk === "pdf" ? L("Abrir PDF ↗", "Open PDF ↗") : L("Abrir archivo ↗", "Open file ↗");
        html += `<div class="open-row"><a class="btn-link primary" href="${esc(n.file_uri)}" target="_blank" rel="noopener noreferrer">${label}</a></div>`;
      }
      html += `<p class="meta" title="${esc(n.path)}"><strong>${L("Ruta", "Path")}:</strong> ${esc(shortPath(n.path))}</p>`;
    } else {
      html += `<p class="meta"><strong>${L("Fuente", "Source")}:</strong> ${esc(n.domain)} · ${n.degree || 0} ${L("conexiones", "connections")}</p>`;
      html += `<div class="open-row"><a class="btn-link primary" href="${esc(n.url)}" target="_blank" rel="noopener noreferrer">${L("Abrir sitio ↗", "Open site ↗")}</a></div>`;
      html += `<p class="meta"><a href="${esc(n.url)}" target="_blank" rel="noopener noreferrer" title="${esc(n.url)}">${esc(shortUrl(n.url))}</a></p>`;
    }
    if (n.timestamp) html += `<p class="meta"><strong>${L("Fecha", "Date")}:</strong> ${esc(n.timestamp.replace("T", " ").slice(0, 16))}</p>`;

    if (prev.length) {
      html += `<div class="section-label">← ${L("Vino de", "Came from")} (${prev.length})</div><ul class="item-list">`;
      for (const p of prev) {
        const link = p.kind === "page" && p.url
          ? `<a class="item-open" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer" title="${L("Abrir sitio", "Open site")}">↗</a>` : "";
        html += `<li class="item-row" data-id="${esc(p.id)}"><span class="item-label">${esc(p.label)}</span>${link}</li>`;
      }
      html += `</ul>`;
    }
    if (next.length) {
      html += `<div class="section-label">→ ${L("Llevó a", "Led to")} (${next.length})</div><ul class="item-list">`;
      for (const p of next) {
        const link = p.kind === "page" && p.url
          ? `<a class="item-open" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer" title="${L("Abrir sitio", "Open site")}">↗</a>` : "";
        html += `<li class="item-row" data-id="${esc(p.id)}"><span class="item-label">${p.kind === "file" ? "⬇ " : ""}${esc(p.label)}</span>${link}</li>`;
      }
      html += `</ul>`;
    }

    inspectorEl.innerHTML = html;
    const inspThumb = inspectorEl.querySelector("#insp-thumb");
    if (inspThumb) inspThumb.addEventListener("click", () => openLightbox(n));
    inspectorEl.querySelectorAll(".item-row[data-id]").forEach(li => {
      li.addEventListener("click", ev => {
        if (ev.target.closest("a")) return;
        selectNode(li.getAttribute("data-id"), { focus: true });
      });
    });
  }

  const shortUrl = u => {
    const raw = String(u || "");
    try {
      const p = new URL(raw);
      const host = p.hostname.replace(/^www\\./, "");
      const rest = (p.pathname === "/" ? "" : p.pathname) + (p.search ? "…" : "");
      return clip(host + rest, 42);
    } catch {
      return clip(raw, 42);
    }
  };
  const shortPath = p => {
    const parts = String(p || "").replace(/\\\\/g, "/").split("/").filter(Boolean);
    return parts.length <= 2 ? parts.join("/") : "…/" + parts.slice(-2).join("/");
  };
  const tidyUrls = txt => String(txt || "").replace(/https?:\\/\\/[^\\s"')\\]]+/g, m => shortUrl(m));

  let leftMode = "sessions";   // "sessions" | "files" | "loops"
  const leftHintEl = document.getElementById("left-hint");
  const DAY = 86400000;
  function dayLabel(ts) {
    if (!ts) return L("Sin fecha", "No date");
    const d = new Date(ts * 1000); d.setHours(0, 0, 0, 0);
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const diff = Math.round((today - d) / DAY);
    if (diff === 0) return L("Hoy", "Today");
    if (diff === 1) return L("Ayer", "Yesterday");
    return d.toLocaleDateString(LANG, { weekday: "short", day: "numeric", month: "short" });
  }
  const hhmm = ts => ts ? new Date(ts * 1000).toLocaleTimeString(LANG, { hour: "2-digit", minute: "2-digit" }) : "";
  function withDayHeads(items, tsOf, rowHtml, isActiveItem = () => false) {
    const groups = [];
    const byLabel = new Map();
    for (const it of items) {
      const lbl = dayLabel(tsOf(it));
      let g = byLabel.get(lbl);
      if (!g) { g = { lbl, items: [], hasActive: false }; byLabel.set(lbl, g); groups.push(g); }
      g.items.push(it);
      if (isActiveItem(it)) g.hasActive = true;
    }
    const searching = Boolean(searchInput.value.trim());
    return groups.map((g, idx) => {
      const openAttr = (searching || idx === 0 || g.hasActive) ? " open" : "";
      return `
        <details class="day-group"${openAttr}>
          <summary><span>${esc(g.lbl)}</span><span class="day-meta">${g.items.length} <span class="day-chev">▾</span></span></summary>
          <div class="day-items">${g.items.map(rowHtml).join("")}</div>
        </details>`;
    }).join("");
  }
  function activateStory(id) {
    activeStoryId = id;
    viewMode = "story";
    selectedNodeId = null;
    agentKeep = null;
    stopAgentPlay();
    document.getElementById("btn-story").classList.add("active");
    document.getElementById("btn-all").classList.remove("active");
    renderStoryList();
    renderCanvas();
  }
  function originOf(fileNode) {
    const e = (incoming.get(fileNode.id) || [])[0];
    const src = e && nodeById.get(e.source);
    return src ? (src.domain || src.title || "") : "";
  }

  function renderStoryList() {
    const filtered = getFilteredStories();
    if (filtered.length && !filtered.some(s => s.id === activeStoryId)) activeStoryId = filtered[0].id;

    if (leftHintEl) {
      leftHintEl.textContent = leftMode === "loops"
        ? L("Pestañas cerradas y guardadas para retomar", "Saved & closed tabs to pick up later")
        : leftMode === "files"
          ? L("Descargas agrupadas por día", "Downloads grouped by day")
          : L("Recorridos agrupados por día", "Stories grouped by day");
    }

    if (leftMode === "loops") {
      const q = searchInput.value.trim().toLowerCase();
      const items = (data.loops || []).filter(l => !q || `${l.title} ${l.url} ${l.domain}`.toLowerCase().includes(q));
      storyCountEl.textContent = `${items.length}`;
      if (!items.length) { storyListEl.innerHTML = `<p class="meta" style="padding:8px">${L("Nada guardado. Cierra tus pestañas con la extensión.", "Nothing saved yet. Close your tabs with the extension.")}</p>`; return; }
      const order = ["course", "shopping", "application", "work", "reading", "video", "research", "other"];
      const groups = LANG === "es"
        ? { course: "Cursos", shopping: "Compras", application: "Formularios",
            work: "Trabajo", reading: "Lectura", video: "Videos", research: "Investigación IA", other: "Otros" }
        : { course: "Courses", shopping: "Shopping", application: "Forms",
            work: "Work", reading: "Reading", video: "Video", research: "AI research", other: "Other" };
      let html = "";
      let gi = 0;
      for (const k of order) {
        const g = items.filter(l => (l.kind || "other") === k);
        if (!g.length) continue;
        const openAttr = (q || gi < 2) ? " open" : "";
        gi++;
        html += `<details class="day-group"${openAttr}><summary><span>${g[0].emoji} ${esc(groups[k])}</span><span class="day-meta">${g.length} <span class="day-chev">▾</span></span></summary><div class="day-items">` + g.map(l => {
          const c = l.context || {};
          const why = c.searched_for ? `🔍 «${esc(c.searched_for[0])}»` : (c.came_from ? `↩ ${esc(c.came_from)}` : "");
          const dl = c.downloads ? ` · <b>⬇ ${c.downloads.length}</b>` : "";
          return `
        <div class="story-card file-row${l.due ? " loop-due" : ""}" data-loop="${esc(l.url)}">
          <div class="story-row"><span class="story-title" title="${esc(l.url)}">${esc(l.title)}</span></div>
          <div class="story-sub" style="margin-left:0">${esc(l.domain)} · ${L(esc(age(l.idle)) + " sin mirarla", "untouched for " + esc(l.idle))}${dl}</div>
          ${why ? `<div class="story-sub" style="margin-left:0">${why}</div>` : ""}
        </div>`;
        }).join("") + `</div></details>`;
      }
      storyListEl.innerHTML = html;
      storyListEl.querySelectorAll("[data-loop]").forEach(card => card.addEventListener("click", () => {
        const url = card.getAttribute("data-loop");
        const hits = stories.filter(s => s.nodes.some(n => n.url === url)).sort((a, b) => b.maxTs - a.maxTs);
        if (!hits.length) { openUrl(url); return; }
        const node = hits[0].nodes.find(n => n.url === url);
        activateStory(hits[0].id);
        selectNode(node.id, { focus: true });
      }));
      return;
    }

    if (leftMode === "files") {
      const files = filtered.flatMap(s => s.files.map(f => ({ f, s })))
        .sort((a, b) => (b.f.ts || 0) - (a.f.ts || 0));
      storyCountEl.textContent = `${files.length}`;
      if (!files.length) { storyListEl.innerHTML = `<p class="meta" style="padding:8px">No hay descargas que coincidan.</p>`; return; }
      storyListEl.innerHTML = withDayHeads(files, x => x.f.ts, ({ f, s }) => {
        const active = f.id === selectedNodeId ? " active" : "";
        return `
        <div class="story-card file-row${active}" data-story="${esc(s.id)}" data-node="${esc(f.id)}">
          <div class="story-row"><span class="story-time">${hhmm(f.ts)}</span><span class="story-title" title="${esc(f.path || f.title)}">📄 ${esc((f.path || "").split(/[\\/]/).pop() || f.title)}</span></div>
          <div class="story-sub">${L("desde", "from")} ${esc(originOf(f) || L("origen desconocido", "unknown origin"))}</div>
        </div>`;
      }, ({ f }) => f.id === selectedNodeId);
    } else {
      storyCountEl.textContent = activeDomainFilter ? `${filtered.length} · ${activeDomainFilter}` : `${filtered.length}`;
      if (!filtered.length) { storyListEl.innerHTML = `<p class="meta" style="padding:8px">${L("No hay historias que coincidan.", "No matching stories.")}</p>`; return; }
      // Chronological, newest first, grouped by collapsible day.
      const byTime = filtered.slice().sort((a, b) => (b.maxTs - a.maxTs));
      storyListEl.innerHTML = withDayHeads(byTime, s => s.maxTs, s => {
        const isActive = viewMode === "story" && s.id === activeStoryId;
        const nPages = s.pages.length + (s.hidden || 0);
        const bits = [`${nPages} ${nPages === 1 ? L("página", "page") : L("páginas", "pages")}`];
        if (s.files.length) bits.push(`<b>⬇ ${s.files.length}</b>`);
        if (s.sources.length) bits.push(esc(s.sources[0]));
        const fileList = isActive && s.files.length
          ? `<ul class="story-files">${s.files.slice(0, 5).map(f => `<li>📄 ${esc(f.title)}</li>`).join("")}${s.files.length > 5 ? `<li class="meta">+${s.files.length - 5} ${L("más", "more")}</li>` : ""}</ul>`
          : "";
        return `
        <div class="story-card${isActive ? " active" : ""}" data-story="${esc(s.id)}">
          <div class="story-row"><span class="story-time">${hhmm(s.minTs || s.maxTs)}</span><span class="story-title">${esc(s.title)}</span></div>
          <div class="story-sub">${bits.join(" · ")}</div>
          ${fileList}
        </div>`;
      }, s => viewMode === "story" && s.id === activeStoryId);
    }

    storyListEl.querySelectorAll(".story-card").forEach(card => {
      card.addEventListener("click", () => {
        activateStory(card.getAttribute("data-story"));
        const nodeId = card.getAttribute("data-node");
        if (nodeId) selectNode(nodeId, { focus: true });
      });
    });
  }

  if ((data.loops || []).length) document.getElementById("left-mode-loops").hidden = false;
  document.querySelectorAll("#left-mode button").forEach(btn => {
    btn.addEventListener("click", () => {
      leftMode = btn.getAttribute("data-mode");
      document.querySelectorAll("#left-mode button").forEach(b => b.classList.toggle("active", b === btn));
      renderStoryList();
    });
  });

  // Hot nodes & top domains
  const topHot = data.nodes
    .filter(n => n.kind === "page")
    .slice()
    .sort((a, b) => (b.heat || 0) - (a.heat || 0) || (b.degree || 0) - (a.degree || 0))
    .slice(0, 8);
  hotNodesEl.innerHTML = topHot.length
    ? topHot.map(n => `
        <li class="item-row" data-id="${esc(n.id)}">
          <span class="item-label" title="${esc(n.title)}">${esc(n.label)}</span>
          <span class="score hot">🔥${n.heat || 0}</span>
          <a class="item-open" href="${esc(n.url)}" target="_blank" rel="noopener noreferrer" title="${L("Abrir", "Open")}">↗</a>
        </li>`).join("")
    : `<li class="meta">${L("Sin páginas clave aún.", "No key pages yet.")}</li>`;
  hotNodesEl.querySelectorAll(".item-row[data-id]").forEach(li => {
    li.addEventListener("click", ev => {
      if (ev.target.closest("a")) return;
      selectNode(li.getAttribute("data-id"), { focus: true });
    });
  });

  domainsEl.innerHTML = (data.top_domains || []).length
    ? data.top_domains.slice(0, 10).map(d => `
        <li class="item-row" data-domain="${esc(d.domain)}">
          <span class="item-label">${esc(d.domain)}</span>
          <span class="score">${d.bridge_score}</span>
        </li>`).join("")
    : `<li class="meta">${L("Sin datos aún.", "No data yet.")}</li>`;
  domainsEl.querySelectorAll(".item-row[data-domain]").forEach(li => {
    li.addEventListener("click", () => {
      const dom = li.getAttribute("data-domain");
      activeDomainFilter = activeDomainFilter === dom ? "" : dom;
      selectedNodeId = null;
      refreshAll();
    });
  });

  // Pan & Zoom events
  svg.addEventListener("pointerdown", ev => {
    if (ev.target.closest(".node")) return;
    panning = true;
    svg.classList.add("dragging");
    panStart = { x: ev.clientX - panX, y: ev.clientY - panY };
  });
  window.addEventListener("pointermove", ev => {
    if (!panning) return;
    panX = ev.clientX - panStart.x;
    panY = ev.clientY - panStart.y;
    applyTransform(true);
  });
  window.addEventListener("pointerup", () => { panning = false; svg.classList.remove("dragging"); viewport.classList.remove("no-anim"); });
  svg.addEventListener("wheel", ev => {
    ev.preventDefault();
    const factor = ev.deltaY < 0 ? 1.1 : 0.91;
    const next = Math.max(0.06, Math.min(3.0, scale * factor));
    const ratio = next / scale;
    panX = ev.clientX - (ev.clientX - panX) * ratio;
    panY = ev.clientY - (ev.clientY - panY) * ratio;
    scale = next;
    applyTransform(true);
  }, { passive: false });
  svg.addEventListener("click", () => { selectedNodeId = null; agentKeep = null; applyHighlight(); });

  document.getElementById("zoom-in").addEventListener("click", () => zoomBy(1.2));
  document.getElementById("zoom-out").addEventListener("click", () => zoomBy(0.84));
  // ⊡ only re-centres the current view; filters and selection stay (Esc clears them).
  document.getElementById("zoom-fit").addEventListener("click", () => {
    if (selectedNodeId) focusNode(selectedNodeId);
    else if (agentKeep && agentKeep.size) fitNodes(agentKeep);
    else fitView();
  });
  document.getElementById("zoom-fit").title = L("Centrar (F) · si hay una tarjeta seleccionada, la centra", "Center (F) · centers the selected card if any");

  // Keyboard: F fit · J/K or ↓/↑ next/previous story · / search · Esc clear
  function stepStory(delta) {
    const list = getFilteredStories();
    if (!list.length) return;
    const i = Math.max(0, list.findIndex(s => s.id === activeStoryId));
    const next = list[(i + delta + list.length) % list.length];
    activeStoryId = next.id;
    viewMode = "story";
    selectedNodeId = null;
    agentKeep = null;
    document.getElementById("btn-story").classList.add("active");
    document.getElementById("btn-all").classList.remove("active");
    refreshAll();
    const card = storyListEl.querySelector(`[data-story="${next.id}"]`);
    if (card) card.scrollIntoView({ block: "nearest" });
  }
  window.addEventListener("keydown", ev => {
    const typing = ev.target === searchInput || /^(INPUT|TEXTAREA|SELECT)$/.test(ev.target.tagName);
    if (ev.key === "Escape") {
      if (lightbox.open) return;
      const hadFilter = searchInput.value || activeDomainFilter;
      selectedNodeId = null;
      agentKeep = null;
      stopAgentPlay();
      if (hadFilter) { searchInput.value = ""; activeDomainFilter = ""; refreshAll(); }
      else applyHighlight();
      searchInput.blur();
      return;
    }
    if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (ev.key === "f" || ev.key === "F") { document.getElementById("zoom-fit").click(); ev.preventDefault(); }
    else if (ev.key === "/") { searchInput.focus(); ev.preventDefault(); }
    else if (ev.key === "j" || ev.key === "ArrowDown") { stepStory(1); ev.preventDefault(); }
    else if (ev.key === "k" || ev.key === "ArrowUp") { stepStory(-1); ev.preventDefault(); }
    else if (ev.key === "+" || ev.key === "=") zoomBy(1.2);
    else if (ev.key === "-") zoomBy(0.84);
  });

  openStoryBtn.addEventListener("click", () => {
    if (!currentActiveStory) return;
    currentActiveStory.pages
      .slice()
      .sort((a, b) => (b.heat || 0) - (a.heat || 0) || (b.ts || 0) - (a.ts || 0))
      .slice(0, 6)
      .forEach(p => openUrl(p.url));
  });

  function refreshAll() {
    renderStoryList();
    renderCanvas();
  }

  searchInput.addEventListener("input", () => { selectedNodeId = null; refreshAll(); });
  sortSelect.addEventListener("change", () => { selectedNodeId = null; refreshAll(); });
  document.getElementById("btn-story").addEventListener("click", () => {
    viewMode = "story";
    document.getElementById("btn-story").classList.add("active");
    document.getElementById("btn-all").classList.remove("active");
    refreshAll();
  });
  document.getElementById("btn-all").addEventListener("click", () => {
    viewMode = "all";
    document.getElementById("btn-all").classList.add("active");
    document.getElementById("btn-story").classList.remove("active");
    refreshAll();
  });
  window.addEventListener("resize", fitView);

  // ---------------------------------------------------------------- Agent replay
  class KawaiiAgentLoader {
    constructor({ onUpdate, lang = "es", baseSpeed = 400 } = {}) {
      this.onUpdate = onUpdate;
      this.lang = lang === "es" ? "es" : "en";
      this.baseSpeed = baseSpeed;
      this.timer = null;
      this.stopDanceTimer = null;
      this.startTime = 0;
      this.step = 0;
      this.state = "idle";
      this.frames = {
        es: {
          thinking: [
            "(・_・?) pensando.",
            "(・_・?) pensando..",
            "(・_・?) pensando...",
            "(・_・?) pensando... ando",
          ],
          patient: [
            "(・_・;) paciencia, en serio paciencia...",
            "(・_・;) .... ...",
            "(・_・;) la paciencia es la madre de la ciencia...",
            "(・_・;) buscando entre tus grafos...",
          ],
          worried: [
            "(⊙_⊙;) uy, esto está denso...",
            "(°△°;) .... ... ya casito, pere...",
            "(⊙_⊙;) paciencia nivel monje tibetano...",
            "(°△°;) el grafo es grande pero yo puedo...",
          ],
          bingo: "(^ヮ^) 💡 ¡Bingo!",
          dancing: ["\\\\(^ヮ^)/ ♪ ¡Yeap!", "-(^ヮ^)- ¡Urrraa!", "/(^ヮ^)\\\\ ♫", "-(^ヮ^)- ¡Listo!"],
        },
        en: {
          thinking: [
            "(・_・?) thinking.",
            "(・_・?) thinking..",
            "(・_・?) thinking...",
            "(・_・?) still thinking...",
          ],
          patient: [
            "(・_・;) patience, seriously patience...",
            "(・_・;) .... ...",
            "(・_・;) patience is a virtue...",
            "(・_・;) digging through your graph...",
          ],
          worried: [
            "(⊙_⊙;) whoa, this one is deep...",
            "(°△°;) .... ... almost there, hold on...",
            "(⊙_⊙;) zen-level patience activated...",
            "(°△°;) big graph, tiny brain, hang on...",
          ],
          bingo: "(^ヮ^) 💡 Bingo!",
          dancing: ["\\\\(^ヮ^)/ ♪ Yeap!", "-(^ヮ^)- Hooray!", "/(^ヮ^)\\\\ ♫", "-(^ヮ^)- Done!"],
        },
      };
    }
    start() {
      this.stop();
      this.state = "thinking";
      this.startTime = Date.now();
      this.step = 0;
      this._tick();
    }
    triggerBingoAndDance(danceDurationMs = 1600, onDone = null) {
      clearTimeout(this.timer);
      clearTimeout(this.stopDanceTimer);
      this.state = "bingo";
      this.onUpdate(this.frames[this.lang].bingo);
      this.timer = setTimeout(() => {
        this.state = "dancing";
        this.step = 0;
        this._tick();
        this.stopDanceTimer = setTimeout(() => {
          this.stop();
          if (onDone) onDone();
        }, danceDurationMs);
      }, 450);
    }
    stop() {
      clearTimeout(this.timer);
      clearTimeout(this.stopDanceTimer);
      this.state = "done";
      this.onUpdate("");
    }
    _tick() {
      const set = this.frames[this.lang];
      if (this.state === "thinking") {
        const elapsed = Date.now() - this.startTime;
        let list = set.thinking;
        let delay = this.baseSpeed;
        if (elapsed > 9000) { list = set.worried; delay = 950; }
        else if (elapsed > 4000) { list = set.patient; delay = 850; }
        this.onUpdate(list[this.step % list.length]);
        this.step++;
        this.timer = setTimeout(() => this._tick(), delay);
      } else if (this.state === "dancing") {
        this.onUpdate(set.dancing[this.step % set.dancing.length]);
        this.step++;
        this.timer = setTimeout(() => this._tick(), 280);
      }
    }
  }

  const trace = data.agent_trace;
  const agentPanel = document.getElementById("agent-panel");
  let agentStep = -1;
  let agentPlaying = false;
  let agentWaitTimer = null;
  let agentNextTimer = null;
  let kawaiiLoader = null;
  let renderedSteps = new Set();

  function clearAgentTimers() {
    if (agentWaitTimer) { clearTimeout(agentWaitTimer); agentWaitTimer = null; }
    if (agentNextTimer) { clearTimeout(agentNextTimer); agentNextTimer = null; }
  }

  function stopAgentPlay() {
    agentPlaying = false;
    clearAgentTimers();
    if (kawaiiLoader) kawaiiLoader.stop();
    const b = document.getElementById("agent-play");
    if (b) b.textContent = L("▶ Reproducir", "▶ Play");
  }

  function nodesForKeys(keys) {
    const set = new Set(keys || []);
    return data.nodes.filter(n => {
      const local = String(n.id).split("|").slice(1).join("|");
      return set.has(n.url) || set.has(n.path) || set.has(local);
    });
  }

  function highlightGraphForStep(i) {
    if (!trace || !trace.steps[i]) return;
    const hits = nodesForKeys(trace.steps[i].highlight);
    if (!hits.length) { agentKeep = null; selectedNodeId = null; applyHighlight(); return; }
    let best = null, bestCount = 0;
    for (const s of stories) {
      const c = hits.filter(h => s.nodeSet.has(h.id)).length;
      if (c > bestCount || (c === bestCount && c > 0 && s.maxTs > best.maxTs)) { best = s; bestCount = c; }
    }
    if (!best) return;
    searchInput.value = "";
    activeDomainFilter = "";
    activeStoryId = best.id;
    viewMode = "story";
    selectedNodeId = null;
    document.getElementById("btn-story").classList.add("active");
    document.getElementById("btn-all").classList.remove("active");
    renderStoryList();
    renderCanvas();
    agentKeep = new Set(hits.filter(h => best.nodeSet.has(h.id)).map(h => h.id));
    applyHighlight();
    fitNodes(agentKeep);
    pillTitleEl.textContent = `🤖 ${trace.steps[i].tool}`;
    pillSubEl.textContent = `${agentKeep.size} ${agentKeep.size === 1 ? L("tarjeta conectada", "connected card") : L("tarjetas conectadas", "connected cards")}`;
  }

  function scrollChatBottom() {
    const body = document.querySelector(".tab-body");
    if (body) body.scrollTo({ top: body.scrollHeight, behavior: "smooth" });
  }

  function setChatProgress(i) {
    const bar = document.getElementById("agent-progress-bar");
    if (bar) bar.style.width = `${Math.round(((i + 1) / trace.steps.length) * 100)}%`;
    const counter = document.getElementById("chat-counter");
    if (counter) counter.textContent = `${i + 1}/${trace.steps.length}`;
    const feed = document.getElementById("chat-feed");
    if (feed) feed.querySelectorAll(".chat-turn").forEach(el => el.classList.toggle("active", Number(el.dataset.i) === i));
  }

  function simplifyTrail(line) {
    // Turn raw "← 🔍 'q' → q - Google Search → «Page» → Next → Final" into a short, readable path.
    const clean = tidyUrls(line).trim();
    if (!clean.includes("→")) return clip(clean, 120);
    const parts = clean
      .replace(/^[←→]\\s*/, "")
      .split("→")
      .map(s => s.replace(/^[«»"']|[«»"']$/g, "").trim())
      .filter(s => s && !/- Google Search$/i.test(s) && !/^Google results$/i.test(s))
      .map(s => clip(s.replace(/\\s*[-–|·]\\s*(Stack Overflow|Wikipedia|BBC Learning English|EnglishClub|Devpost|Relate docs).*$/i, ""), 34));
    const unique = [];
    for (const p of parts) {
      if (!unique.length || unique[unique.length - 1].toLowerCase() !== p.toLowerCase()) unique.push(p);
    }
    const picked = unique.length <= 3 ? unique : [unique[0], "…", unique[unique.length - 1]];
    return picked.join(" → ");
  }

  function formatBotBody(lines) {
    const out = [];
    for (const raw of (lines || []).slice(0, 4)) {
      const s = tidyUrls(raw).trim();
      if (!s) continue;
      if (s.startsWith("🧠")) {
        out.push(`<p class="msg-item note"><span class="msg-item-tag">${L("Nota", "Note")}</span>${esc(clip(s.replace(/^🧠\\s*/, ""), 115))}</p>`);
      } else if (s.startsWith("←")) {
        out.push(`<p class="msg-item"><span class="msg-item-tag">${L("Antes", "Before")}</span>${esc(simplifyTrail(s))}</p>`);
      } else if (s.startsWith("→")) {
        out.push(`<p class="msg-item"><span class="msg-item-tag">${L("Después", "Next")}</span>${esc(simplifyTrail(s))}</p>`);
      } else if (s.startsWith("⬇") || s.startsWith("📄")) {
        out.push(`<p class="msg-item"><span class="msg-item-tag">${L("Archivo", "File")}</span>${esc(clip(s.replace(/^[⬇📄]\\s*/, ""), 95))}</p>`);
      } else if (s.startsWith("🔍")) {
        out.push(`<p class="msg-item"><span class="msg-item-tag">${L("Recorrido", "Trail")}</span>${esc(simplifyTrail(s.replace(/^🔍\\s*/, "")))}</p>`);
      } else if (!out.length) {
        out.push(`<p class="msg-lead">${esc(clip(s.replace(/^[🔎📌⏰↩️🧵]\\s*/, ""), 125))}</p>`);
      } else {
        out.push(`<p class="msg-item">${esc(simplifyTrail(s))}</p>`);
      }
    }
    return out.join("");
  }

  function ensureTurnDom(i, { withAnswer = true } = {}) {
    const feed = document.getElementById("chat-feed");
    if (!feed || !trace || !trace.steps[i]) return null;
    const st = trace.steps[i];
    let turn = feed.querySelector(`.chat-turn[data-i="${i}"]`);
    if (!turn) {
      turn = document.createElement("div");
      turn.className = "chat-turn";
      turn.dataset.i = String(i);
      const qText = st.question ? ((LANG === "es" && st.question_es) || st.question) : (st.at || st.tool);
      turn.innerHTML = `
        <div class="msg-user-wrap">
          <span class="msg-sender">${L("Yo", "You")}</span>
          <div class="msg-user">${esc(qText)}</div>
        </div>`;
      turn.addEventListener("click", ev => {
        if (ev.target.closest("details.msg-tech")) return;
        stopAgentPlay();
        agentStep = i;
        setChatProgress(i);
        highlightGraphForStep(i);
      });
      feed.appendChild(turn);
    }
    if (withAnswer && !turn.querySelector(".msg-bot")) {
      const lines = (LANG === "es" && st.lines_es) || st.lines || [];
      const bot = document.createElement("div");
      bot.className = "msg-bot";
      bot.innerHTML = `
        <div class="msg-bot-head">
          <span class="msg-bot-name"><i class="msg-bot-dot"></i>Organ</span>
          <span class="agent-num">${i + 1}/${trace.steps.length}</span>
        </div>
        <div class="msg-body">${formatBotBody(lines)}</div>
        <details class="msg-tech">
          <summary>${L("Ver consulta técnica", "Technical query")}</summary>
          <div class="msg-tool" title="${esc(st.call)}">${esc(tidyUrls(st.call))}</div>
        </details>`;
      turn.appendChild(bot);
      renderedSteps.add(i);
    }
    return turn;
  }

  function showAgentStep(i, { animate = false, autoNext = false } = {}) {
    if (!trace || !trace.steps[i]) return;
    clearAgentTimers();
    agentStep = i;
    setChatProgress(i);

    const thinkBubble = document.getElementById("chat-thinking");
    if (!animate || renderedSteps.has(i)) {
      if (kawaiiLoader) kawaiiLoader.stop();
      if (thinkBubble) thinkBubble.textContent = "";
      // Make sure earlier steps up to i exist so the chat feels continuous
      for (let k = 0; k <= i; k++) ensureTurnDom(k, { withAnswer: true });
      setChatProgress(i);
      highlightGraphForStep(i);
      const turn = document.querySelector(`.chat-turn[data-i="${i}"]`);
      if (turn) turn.scrollIntoView({ block: "nearest", behavior: "smooth" });
      if (autoNext && agentPlaying && i < trace.steps.length - 1) {
        agentNextTimer = setTimeout(() => showAgentStep(i + 1, { animate: true, autoNext: true }), 3200);
      } else if (autoNext && i >= trace.steps.length - 1) {
        stopAgentPlay();
      }
      return;
    }

    // Simulated realistic turn: 1) User sends message -> 2) Organ thinks -> 3) Bingo + Graph lights up + Reply!
    ensureTurnDom(i, { withAnswer: false });
    const feed = document.getElementById("chat-feed");
    if (feed && thinkBubble) feed.appendChild(thinkBubble);
    scrollChatBottom();

    if (kawaiiLoader) kawaiiLoader.start();
    agentWaitTimer = setTimeout(() => {
      ensureTurnDom(i, { withAnswer: true });
      setChatProgress(i);
      highlightGraphForStep(i);
      scrollChatBottom();
      if (kawaiiLoader) {
        kawaiiLoader.triggerBingoAndDance(1150, () => {
          if (autoNext && agentPlaying) {
            if (i < trace.steps.length - 1) {
              agentNextTimer = setTimeout(() => showAgentStep(i + 1, { animate: true, autoNext: true }), 2200);
            } else {
              stopAgentPlay();
            }
          }
        });
      }
    }, 1150);
  }

  function resetAgentChat() {
    stopAgentPlay();
    renderedSteps.clear();
    agentStep = -1;
    const feed = document.getElementById("chat-feed");
    const thinkBubble = document.getElementById("chat-thinking");
    if (feed) {
      feed.innerHTML = "";
      if (thinkBubble) { thinkBubble.textContent = ""; feed.appendChild(thinkBubble); }
    }
    showAgentStep(0, { animate: true, autoNext: false });
  }

  if (trace && trace.steps && trace.steps.length) {
    document.getElementById("tab-btn-agent").hidden = false;
    agentPanel.innerHTML = `
      <div class="chat-head">
        <h3>🤖 ${L("Conversación con Organ", "Chat with Organ")}</h3>
        <span id="chat-counter" class="chat-counter">1/${trace.steps.length}</span>
      </div>
      <div class="agent-controls">
        <button id="agent-prev" type="button" title="${L("Anterior (←)", "Previous (←)")}">◀</button>
        <button id="agent-play" type="button" class="primary">${L("▶ Reproducir", "▶ Play")}</button>
        <button id="agent-next" type="button" title="${L("Siguiente (→)", "Next (→)")}">▶|</button>
        <button id="agent-reset" type="button" title="${L("Reiniciar chat", "Restart chat")}">↺</button>
      </div>
      <div class="agent-progress"><div id="agent-progress-bar" class="agent-progress-bar"></div></div>
      <div id="chat-feed" class="chat-feed">
        <div id="chat-thinking" class="msg-thinking" aria-live="polite"></div>
      </div>`;

    const thinkEl = document.getElementById("chat-thinking");
    kawaiiLoader = new KawaiiAgentLoader({
      lang: LANG,
      baseSpeed: 320,
      onUpdate: txt => { if (thinkEl) thinkEl.textContent = txt; },
    });

    document.getElementById("agent-prev").addEventListener("click", () => {
      stopAgentPlay();
      showAgentStep(Math.max(0, agentStep - 1), { animate: false });
    });
    document.getElementById("agent-next").addEventListener("click", () => {
      stopAgentPlay();
      const nextIdx = Math.min(trace.steps.length - 1, agentStep + 1);
      showAgentStep(nextIdx, { animate: !renderedSteps.has(nextIdx) });
    });
    document.getElementById("agent-reset").addEventListener("click", resetAgentChat);
    document.getElementById("agent-play").addEventListener("click", ev => {
      if (agentPlaying) { stopAgentPlay(); return; }
      agentPlaying = true;
      ev.currentTarget.textContent = L("⏸ Pausa", "⏸ Pause");
      if (agentStep >= trace.steps.length - 1) {
        renderedSteps.clear();
        agentStep = -1;
        const feed = document.getElementById("chat-feed");
        if (feed) { feed.innerHTML = ""; feed.appendChild(thinkEl); }
      }
      showAgentStep(agentStep + 1, { animate: true, autoNext: true });
    });
  }

  // Initial render
  refreshAll();
  if (stories.length && stories[0].hotNode) selectNode(stories[0].hotNode.id);
  if (trace && trace.steps && trace.steps.length) {
    switchTab("agent");
    if (drawerRight.classList.contains("collapsed")) {
      drawerRight.classList.remove("collapsed");
      toggleRightBtn.classList.add("on");
    }
    // Start immediately with the first turn animated cleanly into the chat!
    showAgentStep(0, { animate: true, autoNext: false });
    window.addEventListener("keydown", ev => {
      if (document.activeElement && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
      if (!document.getElementById("tab-agent").classList.contains("active")) return;
      if (ev.key === "ArrowRight") { ev.preventDefault(); document.getElementById("agent-next")?.click(); }
      else if (ev.key === "ArrowLeft") { ev.preventDefault(); document.getElementById("agent-prev")?.click(); }
      else if (ev.key === " ") { ev.preventDefault(); document.getElementById("agent-play")?.click(); }
    });
  }
})();
</script>
</body>
</html>
"""
