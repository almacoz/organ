"""
server.py - tiny local HTTP bridge between the browser extension and the graph.

    python cli.py serve            # http://127.0.0.1:47811

The extension (extension/) talks only to this process; nothing leaves the machine.

Endpoints (JSON):
    GET  /health                  -> {"ok": true, ...}
    POST /tabs     {tabs, close, capture} -> save a snapshot of open tabs; close=true marks them 'parked';
                                  capture=true (user pressed Save) lets AI-thread tabs carry `snapshot.text`
    GET  /loops                   -> pending tabs + reminders, with graph context
    GET  /commands                -> what the agent asked the browser to do (open pages / clear history), once
    POST /commands/done {id, status, result} -> the extension reports back
    POST /nudges   {}             -> what to notify now (and mark it as notified)
    POST /resolve  {id, action, days} -> mark a loop done / snooze it

Who may call it:
    * only 127.0.0.1 / localhost (Host header checked too, against DNS rebinding);
    * every request must carry `X-BrowserGraph: 1`. A web page cannot send a custom header to
      another origin without a CORS preflight, and this server answers no preflight, so ordinary
      websites can neither read nor write through it;
    * if an Origin header is present it must be a browser-extension origin.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import loops
from db import GraphLockedError, open_graph

DEFAULT_PORT = 47811
MAX_BODY = 2_000_000
_EXT_ORIGINS = ("chrome-extension://", "moz-extension://", "safari-web-extension://", "extension://")


class _State:
    db: str | None = None
    sync_every: float = 0          # seconds; 0 = never sync from the server
    last_sync: float = 0.0
    version: int = 0               # bumped whenever the graph may have changed (sync, saved tabs, ...)
    page_cache: dict = {}                # profile -> (version, built_at, html): switching EN/ES must not rebuild it
    log = staticmethod(lambda msg: print(msg, file=sys.stderr))


def _sync_loop(first_delay: float = 60.0) -> None:
    """Keep the history layer fresh in the background, so new tabs get their search / download context.
    Never on the request path: a click in the extension must not wait for a sync of every profile."""
    delay = first_delay
    while True:
        time.sleep(delay)
        delay = _State.sync_every
        _State.last_sync = time.time()
        try:
            from sync import sync
            sync(_State.db, log=lambda m: None)
            _State.version += 1
            _State.log(f"history synced in {time.time() - _State.last_sync:.1f} s")
        except GraphLockedError:  # someone else (an agent, a request) has the file: try again soon
            delay = 60.0
            _State.log("history sync postponed 1 min: the graph was busy")
        except Exception as exc:  # no browser found... the bridge keeps working
            _State.log(f"sync skipped: {exc}")


class Handler(BaseHTTPRequestHandler):
    server_version = "BrowserGraph/1"

    # -- guards -------------------------------------------------------------- #
    def _allowed(self) -> str | None:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return "bad host"
        if self.headers.get("X-BrowserGraph") != "1":
            return "missing X-BrowserGraph header"
        origin = self.headers.get("Origin")
        if origin and not origin.startswith(_EXT_ORIGINS):
            return "origin not allowed"
        return None

    def _send(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("body too large")
        data = json.loads(self.rfile.read(n) or b"{}") if n else {}
        if not isinstance(data, dict):
            raise ValueError("JSON object expected")
        return data

    def log_message(self, fmt: str, *args: Any) -> None:   # quiet by default
        pass

    # -- routes -------------------------------------------------------------- #
    def do_OPTIONS(self) -> None:        # no CORS preflight is ever approved
        self._send(403, {"error": "forbidden"})

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def _dashboard(self) -> None:
        """The story viewer, rendered live from the graph (opened by hand in a browser, so no custom header)."""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost") or self.headers.get("Origin"):
            return self._send(403, {"error": "forbidden"})
        try:
            demo = Path(_State.db or "").name == "demo.rl" and (Path(_State.db).parent / "index.html")
            if demo and demo.exists():          # demo graph: the prebuilt page that includes the agent replay
                html = demo.read_text(encoding="utf-8")
                body = html.encode()
            else:
                # ?profile=ext:... (sent by the extension's "Open dashboard") shows only that browser profile,
                # so one Google account never sees another account's stories. No parameter: every profile.
                want = (parse_qs(self.path.partition("?")[2]).get("profile", [""])[0] or "").strip()[:80]
                ver, built, cached = _State.page_cache.get(want, (-1, 0.0, b""))
                if ver == _State.version and time.time() - built < 120 and cached:
                    body = cached              # same data: the language is applied in the page itself
                else:
                    from viewer import render_html
                    with open_graph(_State.db, read_only=True) as g:
                        prof = g._ext_profile_map().get(want, "") if want.startswith("ext:") else want
                        label = g._profile_labels().get(prof, "") if prof else ""
                        title = f"Organ · {label}" if label else "Organ"
                        body = render_html(g.export_graph(profile=prof), title=title).encode()
                    _State.page_cache[want] = (_State.version, time.time(), body)
        except GraphLockedError as exc:
            return self._send(503, {"error": str(exc)})
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _dispatch(self, method: str) -> None:
        if method == "GET" and self.path.partition("?")[0] in ("/", "/dashboard"):
            return self._dashboard()
        why = self._allowed()
        if method == "POST" and not why and self.path.partition("?")[0].rstrip("/") in ("/tabs", "/resolve", "/adopt"):
            _State.version += 1                # saved tabs, resolved loops... the dashboard must be rebuilt
        if why:
            return self._send(403, {"error": why})
        path, _, query = self.path.partition("?")
        path = path.rstrip("/") or "/"
        # The extension sends the browser UI language (?lang=es-CO) and its per-profile id (?profile=ext:...).
        qs = parse_qs(query)
        lang = loops.lang_of(qs.get("lang", [""])[0] or self.headers.get("Accept-Language", ""))
        try:
            body = self._body() if method == "POST" else {}
            profile = (qs.get("profile", [""])[0] or self.headers.get("X-Organ-Profile", "")
                       or (str(body.get("profile") or "") if isinstance(body, dict) else "")).strip()
            if (method, path) == ("GET", "/health"):
                return self._send(200, {"ok": True})
            if (method, path) == ("POST", "/tabs"):
                tabs = body.get("tabs") or []
                if not isinstance(tabs, list):
                    raise ValueError("tabs must be a list")
                with open_graph(_State.db) as g:
                    res = g.save_tabs(tabs, close=bool(body.get("close")), capture=body.get("capture") is True,
                                      profile=profile)
                _State.log(f"tabs: saved {res['saved_count']}" + (f", {res.get('parked_count', 0)} to close" if res["parked"] else "")
                           + (f" [{profile}]" if profile else ""))
                return self._send(200, res)
            if (method, path) == ("GET", "/loops"):
                with open_graph(_State.db) as g:
                    return self._send(200, g.open_loops(limit=60, lang=lang, profile=profile))
            if (method, path) == ("GET", "/threads"):
                with open_graph(_State.db) as g:
                    return self._send(200, g.loop_threads(limit=60, lang=lang, profile=profile))
            if (method, path) == ("POST", "/nudges"):
                with open_graph(_State.db) as g:
                    return self._send(200, {"nudges": g.due_nudges(mark=body.get("mark", True) is not False,
                                                                   lang=lang, profile=profile)})
            if (method, path) == ("POST", "/resolve"):
                with open_graph(_State.db) as g:
                    res = g.resolve_loop(str(body.get("id", "")), str(body.get("action", "done")),
                                         float(body.get("days", 1)))
                return self._send(400 if "error" in res else 200, res)
            if (method, path) == ("GET", "/adoptable"):
                with open_graph(_State.db) as g:
                    return self._send(200, {"profiles": g.adoptable_tabs(profile)})
            if (method, path) == ("POST", "/adopt"):
                with open_graph(_State.db) as g:
                    res = g.adopt_tabs(profile, str(body.get("from", "")))
                _State.log(f"tabs: {res.get('adopted', 0)} adopted by [{profile}]")
                return self._send(400 if "error" in res else 200, res)
            if (method, path) == ("GET", "/last-closed"):
                with open_graph(_State.db) as g:
                    return self._send(200, g.last_closed_batch(profile))
            if (method, path) == ("GET", "/commands"):
                with open_graph(_State.db) as g:
                    cmds = g.take_commands(profile)
                for c in cmds:
                    _State.log(f"command {c['action']} -> extension [{profile}]")
                return self._send(200, {"commands": cmds})
            if (method, path) == ("POST", "/commands/done"):
                with open_graph(_State.db) as g:
                    res = g.finish_command(str(body.get("id", "")), str(body.get("status", "")),
                                           body.get("result") if isinstance(body.get("result"), dict) else {})
                return self._send(200, res)
            return self._send(404, {"error": "not found"})
        except GraphLockedError as exc:
            return self._send(503, {"error": str(exc)})
        except (ValueError, json.JSONDecodeError) as exc:
            return self._send(400, {"error": str(exc)})
        except Exception as exc:        # never drop the connection: the extension would report "bridge off"
            _State.log(f"{method} {path} failed: {exc!r}")
            return self._send(500, {"error": "internal error, see the bridge log"})


def serve(db: str | None = None, port: int = DEFAULT_PORT, sync_every: float = 0) -> None:
    _State.db, _State.sync_every = db, sync_every
    class _Quiet(HTTPServer):
        def handle_error(self, request, client_address):   # a closed popup / reloaded extension aborts requests: not an error
            if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
                return
            super().handle_error(request, client_address)

    httpd = _Quiet(("127.0.0.1", port), Handler)
    if sync_every:
        import threading
        threading.Thread(target=_sync_loop, name="organ-sync", daemon=True).start()
    print(f"BrowserGraph bridge on http://127.0.0.1:{port}  (Ctrl+C to stop)", file=sys.stderr)
    # Requests run in a worker thread so Ctrl+C always works: a query busy inside Relate's native code
    # can't receive the signal, but the main thread can, and then exits without waiting for it.
    import os
    import threading
    worker = threading.Thread(target=httpd.serve_forever, name="organ-bridge", daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.5)
    except KeyboardInterrupt:
        print("\nOrgan bridge stopped.", file=sys.stderr)
        sys.stderr.flush()
        os._exit(0)
