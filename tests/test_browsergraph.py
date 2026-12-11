"""
End-to-end tests on the fake demo history (no real browser data involved).

    pip install -r requirements-dev.txt
    pytest -q
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from db import check_read_only_cypher, open_graph, parse_when  # noqa: E402
from sync import search_term_of, sync  # noqa: E402


def _make_history(path: Path, noise: int = 0) -> Path:
    cmd = [sys.executable, str(ROOT / "demo" / "make_demo_history.py"), "--out", str(path)]
    if noise:
        cmd += ["--noise", str(noise)]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("demo")
    hist = _make_history(tmp / "History")
    db = tmp / "demo.rl"
    sync(db, history_path=hist, log=lambda _: None)
    return db


@pytest.fixture()
def writable(demo, tmp_path) -> Path:
    """A private copy for tests that annotate (keeps the shared fixture clean)."""
    dst = tmp_path / "copy.rl"
    (shutil.copytree if demo.is_dir() else shutil.copy2)(demo, dst)
    return dst


# ---------------------------------------------------------------- sync ----

def test_sync_skips_iframes_and_non_web_urls(demo):
    with open_graph(demo, read_only=True) as g:
        urls = {r["u"] for r in g.run("MATCH (p:Page) RETURN p.url AS u")}
    assert not any(u.startswith("chrome://") for u in urls)
    assert "https://ads.example-cdn.com/frame" not in urls


def test_resync_is_idempotent(demo, tmp_path):
    with open_graph(demo, read_only=True) as g:
        before = g.stats()
    db = tmp_path / "again.rl"
    shutil.copy2(demo, db) if demo.is_file() else shutil.copytree(demo, db)
    hist = _make_history(tmp_path / "History")   # same scenario, new timestamps -> new history
    sync(db, history_path=hist, log=lambda _: None)
    sync(db, history_path=hist, log=lambda _: None)
    sync(db, history_path=hist, full=True, log=lambda _: None)
    with open_graph(db, read_only=True) as g:
        after = g.stats()
    # one extra copy of the scenario at most, never more, however often we re-sync
    assert after["navigations"] == 2 * before["navigations"]


def test_moved_history_keeps_its_watermark(tmp_path):
    hist = _make_history(tmp_path / "History")
    db = tmp_path / "m.rl"
    sync(db, history_path=hist, log=lambda _: None)
    moved = tmp_path / "elsewhere" / "History"
    moved.parent.mkdir()
    shutil.copy2(hist, moved)
    sync(db, history_path=moved, full=True, log=lambda _: None)
    with open_graph(db, read_only=True) as g:
        n1 = g.stats()["navigations"]
    sync(db, history_path=hist, full=True, log=lambda _: None)
    with open_graph(db, read_only=True) as g:
        assert g.stats()["navigations"] == n1


def test_two_history_files_do_not_share_a_watermark(tmp_path):
    """Regression: with a shared key, the second file was silently skipped."""
    a = _make_history(tmp_path / "A", noise=50)
    b = _make_history(tmp_path / "B")
    db = tmp_path / "two.rl"
    sync(db, history_path=a, log=lambda _: None)
    with open_graph(db, read_only=True) as g:
        n_a = g.stats()["navigations"]
    sync(db, history_path=b, log=lambda _: None)
    with open_graph(db, read_only=True) as g:
        assert g.stats()["navigations"] > n_a


def test_search_term_parsing():
    assert search_term_of("https://www.google.com/search?q=hnsw+index&hl=en") == "hnsw index"
    assert search_term_of("https://duckduckgo.com/?q=Relate%20DB") == "relate db"
    assert search_term_of("https://www.google.com/maps") is None
    assert search_term_of("https://example.com/search?q=x") is None


# ---------------------------------------------------------------- reads ----

def test_file_origin_trail_is_one_session(demo):
    with open_graph(demo, read_only=True) as g:
        res = g.find_file_origin("invoice")
    m = res["matches"][0]
    assert m["file"]["filename"] == "invoice-8841.pdf"
    assert m["trails"][0]["hops"] == 3
    assert m["trails"][0]["pages"][0]["title"] == "Inbox (3) - mail"


def test_old_session_is_not_stitched(demo):
    """The same relatedb.ai -> docs link was clicked 40 days earlier; it must not join the trail."""
    with open_graph(demo, read_only=True) as g:
        res = g.find_file_origin("relate-cli")
    trails = res["matches"][0]["trails"]
    assert len(trails) == 1
    assert trails[0]["pages"][0]["title"].startswith("Meet Relate by Neo4j")
    # the trail's hops are from 3 days ago, not from the 40-day-old visit of the same link
    assert trails[0]["last_hop_at"] > res["matches"][0]["file"]["downloaded_at"][:10]


def test_graph_context_fallback(demo):
    with open_graph(demo, read_only=True) as g:
        res = g.find_file_origin("neo4j")
    assert res["matches"][0]["matched_via"] == "graph_context"
    assert res["matches"][0]["file"]["filename"] == "relate-cli-linux-x86_64.tar.gz"


def test_find_searches_reaches_download(demo):
    with open_graph(demo, read_only=True) as g:
        res = g.find_searches("sqlite locked")
    s = res["searches"][0]
    assert s["term"] == "sqlite database is locked python"
    assert "aiosqlite-0.21.0-py3-none-any.whl" in [d["filename"] for d in s["downloads"]]


def test_timeline_groups_sessions(demo):
    with open_graph(demo, read_only=True) as g:
        res = g.timeline("7d", "now")
    assert res["sessions_found"] == 10   # the 8 original sessions + the last two evenings of the learning topics
    terms = [t for s in res["sessions"] for t in s["searched_for"]]
    assert "relate cypher shortestpath" in terms
    files = [d["filename"] for s in res["sessions"] for d in s["downloads"]]
    assert "bogota-air-quality.csv" in files


def test_find_connection_across_sessions(demo):
    with open_graph(demo, read_only=True) as g:
        res = g.find_connection("Inkpath-0.9.0", "Relate - embedded graph database")
    assert res["connected"] and res["hops"] == 5
    assert res["single_session"] is False
    assert "←" in res["breadcrumb"] and "→" in res["breadcrumb"]


def test_domains_have_signal(demo):
    with open_graph(demo, read_only=True) as g:
        doms = {d["domain"]: d for d in g.top_connected_domains(limit=50)["domains"]}
    assert doms["reddit.com"]["gateway_downloads"] == 1
    assert doms["stackoverflow.com"]["bridge_paths"] >= 1


# ---------------------------------------------------------------- cypher ---

@pytest.mark.parametrize("q", ["CREATE (:X)", "MATCH (n) DETACH DELETE n", "match (n) set n.a = 1",
                               "MERGE (:Tag {name:'x'})"])
def test_write_cypher_is_rejected(demo, q):
    assert check_read_only_cypher(q)
    with open_graph(demo, read_only=True) as g:
        assert "error" in g.run_read_only(q)


def test_read_cypher_with_keyword_in_string(demo):
    with open_graph(demo, read_only=True) as g:
        res = g.run_read_only("MATCH (p:Page) WHERE p.title = 'CREATE something' RETURN count(p) AS n")
    assert res["rows"] == [{"n": 0}]


def test_read_only_connection_refuses_writes_even_without_the_guard(demo):
    with open_graph(demo, read_only=True) as g:
        with pytest.raises(Exception):
            g.run("CREATE (:Intruder)")


# ---------------------------------------------------------------- memory ---

def test_annotate_recall_forget(writable):
    with open_graph(writable) as g:
        res = g.annotate("invoice-8841.pdf", note="paid Dec 1", tags=["Finance"], project="taxes")
        note_id = res["saved"]["note_id"]
        g.annotate("https://billing.acme.io/invoices", project="taxes")
        before = g.stats()
    with open_graph(writable, read_only=True) as g:
        r = g.recall(project="taxes")
        assert {i["title"] for i in r["items"]} == {"invoice-8841.pdf", "Invoices - Acme Billing"}
        assert any(s["location"].endswith("/invoices/8841") for s in r["suggested_additions"])
        origin = g.find_file_origin("invoice-8841")["matches"][0]
        assert origin["agent_memory"]["notes"] == ["paid Dec 1"]
        assert origin["agent_memory"]["tags"] == ["finance"]
    with open_graph(writable) as g:
        assert g.forget(note_id=note_id)["removed_notes"] == 1
        assert g.forget(project="taxes")["deleted_projects"] == 1
        after = g.stats()
    # history layer untouched
    for k in ("pages", "files", "navigations", "downloads", "searches"):
        assert before[k] == after[k]
    assert after["notes"] == 0 and after["projects"] == 0


def test_annotate_ambiguous_target(writable):
    with open_graph(writable) as g:
        res = g.annotate("invoice", note="x")
    assert "ambiguous" in res["error"] and len(res["candidates"]) > 1


# ---------------------------------------------------------------- time -----

def test_parse_when():
    now = 1_800_000_000
    assert parse_when("24h", now=now) == now - 86_400
    assert parse_when("now", now=now) == now
    assert parse_when("2026-12-07T10:00:00+00:00") == 1796637600
    with pytest.raises(ValueError):
        parse_when("next tuesday")


# ---------------------------------------------------------------- viewer / demo ----

def test_export_stories_are_sessions(demo):
    with open_graph(demo, read_only=True) as g:
        d = g.export_graph()
    story_of = {n["id"]: n["story"] for n in d["nodes"]}
    assert all(story_of[e["source"]] == story_of[e["target"]] for e in d["edges"])
    # 15 recent sessions (6 of them the two learning topics) + the 40-day-old visit of the same Relate pages, kept apart
    assert d["sessions_shown"] == 16 == len(set(story_of.values()))
    assert any(n["title"].startswith('🔍 "') for n in d["nodes"])


def test_export_keeps_navigation_when_downloads_dominate(demo):
    """Regression: downloads used to eat the whole node budget, leaving zero NAVIGATED_TO edges."""
    with open_graph(demo, read_only=True) as g:
        d = g.export_graph(max_pages=40, max_files=2)
    kinds = {e["kind"] for e in d["edges"]}
    assert "NAVIGATED_TO" in kinds
    assert sum(n["kind"] == "file" for n in d["nodes"]) <= 2


def test_demo_script_runs_and_highlights(writable):
    from agent_trace import DEMO_SCRIPT, run_demo_script, seed_demo_tabs
    seed_demo_tabs(open_graph, writable)
    trace = run_demo_script(open_graph, writable)
    assert len(trace["steps"]) == len(DEMO_SCRIPT)
    assert not [s for s in trace["steps"] if s["lines"][0].startswith("⚠")]
    with_keys = [s for s in trace["steps"] if s["highlight"]]
    assert len(with_keys) >= 7
    # the note saved by annotate comes back in the next step ("new conversation")
    i = next(k for k, s in enumerate(trace["steps"]) if s["tool"] == "annotate")
    assert any("WAL" in line for line in trace["steps"][i + 1]["lines"])


def test_recorded_trace_roundtrip(tmp_path):
    from agent_trace import append_call, load_recorded
    log = tmp_path / "calls.jsonl"
    append_call(log, "find_file_origin", {"filename_query": "x"}, {"query": "x", "matches": []})
    append_call(log, "run_cypher", {"query": "CREATE (n)"}, {"error": "Only read queries"})
    trace = load_recorded(log)
    assert [s["tool"] for s in trace["steps"]] == ["find_file_origin", "run_cypher"]
    assert trace["steps"][1]["lines"][0].startswith("⚠")


def test_viewer_embeds_agent_tab(demo, tmp_path):
    from viewer import write_viewer
    with open_graph(demo, read_only=True) as g:
        data = g.export_graph()
    out = write_viewer(data, tmp_path / "v.html", agent_trace={"title": "t", "note": "n", "steps": []})
    html = out.read_text(encoding="utf-8")
    assert '"agent_trace"' in html and 'id="tab-btn-agent"' in html


# ---------------------------------------------------------- open loops ----

import time  # noqa: E402

import loops  # noqa: E402
from db import parse_due  # noqa: E402

SO = "https://stackoverflow.com/questions/2740806/python-sqlite-database-is-locked"


def _tab(url, title, idle_days, now):
    return {"url": url, "title": title, "lastAccessed": (now - idle_days * 86400) * 1000}


def test_classify_kinds():
    assert loops.classify("https://www.mercadolibre.com.co/carrito") == "shopping"
    assert loops.classify("https://graphacademy.neo4j.com/courses/x") == "course"
    assert loops.classify("https://example.com/x", "Curso de Python – Módulo 2") == "course"
    assert loops.classify("https://docs.google.com/forms/d/abc/viewform") == "application"
    assert loops.classify("https://www.youtube.com/watch?v=1") == "video"
    assert loops.classify(SO) == "work"
    assert loops.classify("https://example.org/") == "other"
    assert not loops.is_trackable("chrome://newtab/")


def test_save_tabs_park_gone_and_context(writable):
    now = time.time()
    with open_graph(writable) as g:
        r = g.save_tabs([_tab(SO, "SO", 2, now), _tab("https://example.org/a#frag", "A", 0, now),
                         {"url": "chrome://settings", "title": "x"}])
        assert r["saved_count"] == 2 and r["skipped"] == 1
        assert "https://example.org/a" in r["saved"]          # fragment dropped
        # second snapshot without example.org: closed by hand -> 'gone', no longer a loop
        r2 = g.save_tabs([_tab(SO, "SO", 2, now)], close=True)
        assert r2["closed_by_hand"] == 1
        res = g.open_loops(now=now)
    urls = {l["url"]: l for l in res["loops"]}
    assert set(urls) == {SO}
    so = urls[SO]
    assert so["status"] == "parked" and so["kind"] == "work" and so["due"]
    assert so["context"]["searched_for"] == ["sqlite database is locked python"]   # graph context
    assert "sqlite database is locked python" in so["nudge"]


def test_reminders_nudges_and_resolve(writable):
    now = time.time()
    with open_graph(writable) as g:
        g.save_tabs([_tab("https://www.mercadolibre.com.co/carrito", "Carrito", 3, now)])
        saved = g.remind(SO, "Revisa lo de WAL", "in 1h", now=now)
        assert saved["saved"]["id"].startswith("rem:")
        assert g.due_nudges(now=now) and all(n["id"].startswith("tab:") for n in g.due_nudges(now=now, mark=False))
        later = now + 2 * 3600
        nudges = g.due_nudges(now=later)
        assert nudges[0]["id"].startswith("rem:") and nudges[0]["url"] == SO
        assert g.due_nudges(now=later + 60) == []             # nothing twice in a row
        assert g.resolve_loop("tab:https://www.mercadolibre.com.co/carrito", "done")["ok"]
        assert g.resolve_loop(nudges[0]["id"], "snooze", 0.5)["ok"]
        assert "error" in g.resolve_loop("nope", "done")
        res = g.open_loops(now=later)
    assert res["loops"] == [] and res["reminders"][0]["status"] == "pending"


def test_parse_due():
    base = time.mktime((2026, 12, 8, 13, 0, 0, 0, 0, -1))
    assert parse_due("in 2h", now=base) == int(base + 7200)
    assert parse_due("en 3d", now=base) == int(base + 3 * 86400)
    tomorrow = time.localtime(parse_due("mañana", now=base))
    assert (tomorrow.tm_mday, tomorrow.tm_hour) == (9, 9)
    with pytest.raises(ValueError):
        parse_due("someday", now=base)


def test_bridge_rejects_web_pages(writable):
    import http.client
    import threading
    from http.server import HTTPServer

    import server
    server._State.db = str(writable)
    httpd = HTTPServer(("127.0.0.1", 0), server.Handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        return r.status, r.read()
    try:
        assert call("GET", "/loops")[0] == 403                                      # no header
        assert call("GET", "/loops", {"X-BrowserGraph": "1", "Origin": "https://evil.example"})[0] == 403
        assert call("OPTIONS", "/tabs", {"Origin": "https://evil.example"})[0] == 403  # no CORS preflight
        ok = {"X-BrowserGraph": "1", "Origin": "chrome-extension://abc", "Content-Type": "application/json"}
        status, body = call("POST", "/tabs", ok, b'{"tabs": [{"url": "https://www.udemy.com/course/x", "title": "x"}]}')
        assert status == 200 and b'"saved_count": 1' in body
        assert call("GET", "/loops", ok)[0] == 200
    finally:
        httpd.shutdown()


def test_secret_url_params_are_redacted(writable):
    from privacy import redact_url
    assert redact_url("https://a.com/cb?code=abc&next=/home") == "https://a.com/cb?code=REDACTED&next=%2Fhome"
    assert redact_url("https://b.s3.amazonaws.com/f.pdf?X-Amz-Signature=x") == "https://b.s3.amazonaws.com/f.pdf?X-Amz-Signature=REDACTED"
    assert redact_url("https://www.google.com/search?q=hello") == "https://www.google.com/search?q=hello"
    assert redact_url("https://a.com/#access_token=t") == "https://a.com/"
    with open_graph(writable) as g:
        r = g.save_tabs([{"url": "https://app.example.com/reset?token=s3cr3t", "title": "Reset password"}])
        assert r["saved"] == ["https://app.example.com/reset?token=REDACTED"]
        assert not g.run_read_only("MATCH (p:Page) WHERE p.url CONTAINS 's3cr3t' RETURN p.url")["rows"]
        # with close=True a redacted tab stays 'open': the extension can't reopen it, so it doesn't close it
        g.save_tabs([{"url": "https://app.example.com/reset?token=s3cr3t", "title": "Reset password"},
                      {"url": "https://example.org/a", "title": "A"}], close=True)
        st = {l["url"]: l["status"] for l in g.open_loops(include_done=True)["loops"]}
        assert st["https://app.example.com/reset?token=REDACTED"] == "open" and st["https://example.org/a"] == "parked"


def test_nudge_cap_digest_and_archive(writable):
    import datetime as dt
    import loops
    # Midday today: the test moves the clock 2 h forward and must not cross midnight (the cap is per day).
    now = dt.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    day = 86400
    tabs = [{"url": f"https://graphacademy.neo4j.com/courses/c{i}/", "title": f"Course {i}",
             "lastAccessed": (now - 5 * day) * 1000} for i in range(6)]
    tabs.append({"url": "https://blog.example.com/post-old", "title": "Old post", "lastAccessed": (now - 40 * day) * 1000})
    with open_graph(writable) as g:
        g.save_tabs(tabs, now=now)
        first = g.due_nudges(now=now, lang="es-CO")
        assert len(first) == 3 and all(n["title"].endswith("Pendiente") for n in first)
        # daily cap reached: the next poll yields one digest, then nothing for the rest of the day
        second = g.due_nudges(now=now + 1800)
        assert [n["id"].split(":")[0] for n in second] == ["digest"] and "pending" in second[0]["title"]
        assert g.due_nudges(now=now + 3600) == []
        # a reminder the user asked for is never capped
        g.remind("https://graphacademy.neo4j.com/courses/c0/", "finish module 3", "in 1h", now=now)
        assert [n["id"][:4] for n in g.due_nudges(now=now + 2 * 3600)] == ["rem:"]
        # the 40-day-old reading tab was archived, not nudged
        loops_now = g.open_loops(now=now)
        assert loops_now["archived"] == 0 and all("post-old" not in x["url"] for x in loops_now["loops"])
        assert any(x["status"] == "archived" for x in g.open_loops(include_done=True, now=now)["loops"])
    assert loops.lang_of("es_419") == "es" and loops.lang_of("fr") == "en"


def test_install_mcp_config(tmp_path):
    import json
    from cli import install_mcp_config

    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "echo"}}}), encoding="utf-8")

    out_path, entry = install_mcp_config(
        "claude",
        db_path=str(tmp_path / "demo.rl"),
        trace=str(tmp_path / "trace.jsonl"),
        read_only=True,
        config_path=cfg,
    )
    assert out_path == cfg
    saved = json.loads(cfg.read_text(encoding="utf-8"))
    assert "other" in saved["mcpServers"]
    assert saved["mcpServers"]["organ"] == entry
    assert "--db" in entry["args"] and "--read-only" in entry["args"] and "--trace" in entry["args"]

    _, rem = install_mcp_config("claude", config_path=cfg, uninstall=True)
    assert rem["removed"] is True
    after = json.loads(cfg.read_text(encoding="utf-8"))
    assert "organ" not in after["mcpServers"] and "other" in after["mcpServers"]


def test_privacy_firewall_blocks_and_sanitizes(tmp_path):
    from pathlib import Path
    import privacy

    pol_file = tmp_path / "privacy.json"
    privacy.save_policy({"blocked_domains": ["mail.google.com", "web.whatsapp.com"]}, pol_file)
    pol = privacy.load_policy(pol_file)

    assert privacy.is_blocked_url("https://vault.bitwarden.com/#/vault", pol)
    assert privacy.is_blocked_url("https://www.bancolombia.com/personas", pol)
    assert privacy.is_blocked_url("http://192.168.1.10:8080/admin", pol)
    assert privacy.is_blocked_url("https://mail.google.com/mail/u/0/", pol)
    assert not privacy.is_blocked_url("https://relatedb.ai/docs/python", pol)

    home = str(Path.home())
    payload = {
        "file": {
            "filename": "invoice.pdf",
            "path": f"{home}/Downloads/invoice.pdf",
        },
        "note": "Contact alice@company.com with key sk-proj-abcdefghijklmnopqrstuv123456\u200b",
        "blocked_page": {
            "url": "https://web.whatsapp.com/chat/123",
            "title": "Secret chat",
            "domain": "web.whatsapp.com",
        },
        "safe_page": {
            "url": "https://relatedb.ai/docs/python",
            "title": "Relate docs",
            "domain": "relatedb.ai",
        },
    }
    clean = privacy.sanitize_for_agent(payload, pol)
    assert clean["file"]["path"] == "~/Downloads/invoice.pdf"
    assert "alice@company.com" not in clean["note"] and privacy.REDACTED_EMAIL in clean["note"]
    assert "sk-proj-" not in clean["note"] and privacy.REDACTED_SECRET in clean["note"]
    assert "\u200b" not in clean["note"]
    assert clean["blocked_page"]["title"] == privacy.REDACTED_BLOCKED
    assert clean["blocked_page"]["url"] == privacy.REDACTED_BLOCKED
    assert clean["safe_page"]["title"] == "Relate docs"


def test_install_mcp_codex_toml(tmp_path):
    from cli import install_mcp_config

    cfg = tmp_path / "config.toml"
    cfg.write_text('model = "o3"\n\n[mcp_servers.other]\ncommand = "echo"\nargs = ["hi"]\n', encoding="utf-8")

    _, entry = install_mcp_config("codex", db_path=str(tmp_path / "demo.rl"), config_path=cfg)
    text = cfg.read_text(encoding="utf-8")
    assert 'model = "o3"' in text and "[mcp_servers.other]" in text and "[mcp_servers.organ]" in text
    assert entry["command"] in text

    _, rem = install_mcp_config("codex", config_path=cfg, uninstall=True)
    assert rem["removed"] is True
    after = cfg.read_text(encoding="utf-8")
    assert "[mcp_servers.organ]" not in after and "[mcp_servers.other]" in after and 'model = "o3"' in after


def test_ollama_agent_tool_loop(writable, tmp_path):
    import ollama_agent

    trace_file = tmp_path / "ollama_trace.jsonl"
    turns = iter([
        {"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "find_file_origin", "arguments": {"filename_query": "invoice"}}}
        ]}},
        {"message": {"role": "assistant", "content": "Found invoice-8841.pdf from Acme Billing."}},
    ])

    called = []
    reply = ollama_agent.run_turn(
        [],
        "Where did invoice come from?",
        db_path=str(writable),
        trace_path=str(trace_file),
        on_tool=lambda n, a: called.append(n),
        chat_fn=lambda *a, **kw: next(turns),
    )
    assert "invoice-8841.pdf" in reply
    assert called == ["find_file_origin"]
    assert trace_file.is_file() and "find_file_origin" in trace_file.read_text(encoding="utf-8")

    # Smoke-test every tool exposed to Ollama so no method name can drift from db.Graph.
    samples = {
        "find_file_origin": {"filename_query": "invoice"},
        "trace_research_session": {"keyword": "relate"},
        "find_searches": {"keyword": "sqlite"},
        "what_was_i_doing": {"start": "7d", "end": "now"},
        "find_connection": {"a": "invoice-8841.pdf", "b": "mail"},
        "list_open_loops": {},
        "group_open_loops": {},
        "suggest_resume": {},
        "get_top_connected_domains": {},
        "annotate": {"target": "invoice-8841.pdf", "note": "checked"},
        "recall": {"query": "checked"},
        "remind_me": {"target": "graphacademy.neo4j.com", "text": "finish module 3", "when": "tomorrow"},
        "resolve_loop": {"loop_id": "tab:https://nope.example", "action": "done"},
    }
    assert set(samples) | {"sync_history"} == {t["function"]["name"] for t in ollama_agent.TOOLS}
    for tool_name, tool_args in samples.items():
        res = ollama_agent.execute_tool(tool_name, tool_args, db_path=str(writable))
        assert isinstance(res, dict) and "Unknown tool" not in str(res.get("error", ""))
    ro_sync = ollama_agent.execute_tool("sync_history", {}, db_path=str(writable), read_only=True)
    assert "read-only" in ro_sync.get("error", "")


def test_kawaii_cli_loader():
    import io
    import time
    from kawaii_loader import KawaiiCLILoader, detect_lang

    assert detect_lang("¿qué hice ayer?") == "es"
    assert detect_lang("where did I download invoice.pdf?") == "en"

    buf = io.StringIO()
    loader = KawaiiCLILoader(lang="es", stream=buf, enabled=True, base_speed=0.03)
    loader.start()
    time.sleep(0.08)
    loader.log_line("  → find_file_origin(filename_query='invoice')")
    loader.celebrate_and_stop(dance_seconds=0.55)
    out = buf.getvalue()
    assert "pensar" in out or "pensando" in out
    assert "¡Bingo!" in out
    assert "find_file_origin" in out


def test_bilingual_lookup_history_candidates_and_ask(writable):
    """'certificaciones' finds English 'Certified…' pages; unknown course sites in plain history trigger one question."""
    import loops
    import ollama_agent
    import topics
    assert topics.variants("certificaciones")[0] == ["certif"]
    assert ["mongodb"] in topics.variants("mongo db")
    assert topics.guess_lang("cosas importantes para revisar hoy?") == "es"
    now = time.time()
    with open_graph(writable) as g:
        g.run("MERGE (p:Page {url: $u}) SET p.title = $t, p.domain = 'graphacademy.neo4j.com', p.last_visit = $ts",
              {"u": "https://graphacademy.neo4j.com/courses/neo4j-certification/", "ts": int(now - 7200),
               "t": "Neo4j Certified Professional | GraphAcademy"})
        r = g.trace_research_session("certificaciones")
        assert r.get("expanded_to") and any("Certified" in m["page"]["title"] for m in r["matches"])
        g.run("MERGE (p:Page {url: $u}) SET p.title = $t, p.domain = 'learn.mongodb.com', p.last_visit = $ts",
              {"u": "https://learn.mongodb.com/learning-paths/mongodb-python-developer-path",
               "t": "MongoDB Python Developer Path | MongoDB University", "ts": int(now - 3600)})
        loops_ = g.open_loops(lang="es", now=now)
        hist = {h["site"]: h for h in loops_["recent_in_history"]}
        mdb = hist["mongodb.com"]
        assert mdb["kind"] == "course" and not mdb["known"] and mdb["name"] == "MongoDB University"
        assert mdb["title"] == "MongoDB Python Developer Path" and mdb["url"].startswith("https://learn.mongodb.com/")
        assert "MongoDB University" in loops_["ask_user"] and loops_["ask_user"].startswith("Vi actividad")
        assert all("google." not in h["site"] for h in loops_["recent_in_history"])
        # a model asking kind='certification' (not a real kind) must still find the course
        for k in ("certification", "certificaciones", "cursos"):
            assert any(h["site"] == "mongodb.com" for h in g.open_loops(kind=k, now=now)["recent_in_history"])
        assert loops.normalize_kind("whatever") == "" and loops.normalize_kind("compras") == "shopping"
        # noise from the user's real run: videos, social posts and claimed badges are not tasks
        assert not loops.is_history_candidate("course", "https://www.youtube.com/watch?v=1", "(7) Bootcamp AWS")
        assert not loops.is_history_candidate("course", "https://www.linkedin.com/posts/x", "Curso")
        assert not loops.is_history_candidate("course", "https://badgeclaimed.com/b/1", "Badge Claimed")
        assert not loops.is_history_candidate("course", "https://www.google.com/aclk?sa=l&ai=x", "Coursera | Online Courses")
        assert not loops.is_history_candidate("course", "https://www.googleadservices.com/pagead/aclk?x", "Curso")
        assert loops.site_key("links.mckinsey.com") == loops.site_key("mckinsey.com") == "mckinsey.com"
        assert loops.site_key("www.mercadolibre.com.co") == "mercadolibre.com.co"
        assert loops.site_name(["Home - McKinsey Academy", "Sign in - McKinsey Academy"], "mckinsey.com") == "McKinsey Academy"
        assert loops.headline(["Home - McKinsey Academy", "McKinsey.Org Forward Program - McKinsey Academy"]) == \
            "McKinsey.Org Forward Program"
    # the user answers the question -> remind_me on a bare site resolves to the page and makes it 'known'
    res = ollama_agent.execute_tool("remind_me", {"target": "learn.mongodb.com", "text": "Retomar MongoDB",
                                                  "when": "in 3d"}, db_path=str(writable))
    assert "error" not in res
    with open_graph(writable, read_only=True) as g:
        hist = {h["site"]: h for h in g.open_loops(now=now)["recent_in_history"]}
        assert hist["mongodb.com"]["known"]


def test_ollama_agent_nudges_when_model_skips_tools(writable):
    import ollama_agent
    turns = iter([
        {"message": {"role": "assistant", "content": "Revisa tu Gmail y LinkedIn."}},          # recycled, no tool
        {"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "list_open_loops", "arguments": {"kind": "course"}}}]}},
        {"message": {"role": "assistant", "content": "Tienes el módulo 3 de Neo4j pendiente."}},
    ])
    called, seen = [], []

    def chat(messages, **kw):
        seen.append([m.get("role") for m in messages])
        return next(turns)
    reply = ollama_agent.run_turn([], "certificaciones?", db_path=str(writable),
                                  on_tool=lambda n, a: called.append(n), chat_fn=chat)
    assert called == ["list_open_loops"] and len(seen) == 2   # the list is rendered by code: no 3rd model call
    assert seen[1][-1] == "system"                       # the nudge, not the recycled answer, came next
    assert "Gmail" not in reply and ("1." in reply or "No encontré" in reply)


def test_pending_list_is_numbered_and_answerable_by_number(writable):
    import ollama_agent
    now = time.time()
    with open_graph(writable) as g:
        for u, t in (("https://learn.mongodb.com/learning-paths/python", "MongoDB Python Developer Path | MongoDB University"),
                     ("https://www.codigofacilito.com/bootcamps/aws", "Dashboard del Bootcamp fundamentos de AWS | Código Facilito"),
                     ("https://www.youtube.com/watch?v=aws7", "(7) Frontend - Bootcamp Gratuito Fundamentos AWS")):
            g.run("MERGE (p:Page {url: $u}) SET p.title = $t, p.domain = $d, p.last_visit = $ts",
                  {"u": u, "t": t, "d": u.split("/")[2].removeprefix("www."), "ts": int(now - 600)})
        data = g.open_loops(kind="course", lang="es", now=now)
    text, items = ollama_agent.render_open_loops(data, "es", "course")
    assert "1." in text and "Responde con el número" in text and "youtube" not in text.lower()
    n = next(i for i, it in enumerate(items, 1) if "mongodb" in it["url"])
    m = next(i for i, it in enumerate(items, 1) if "codigofacilito" in it["url"])
    assert "learn.mongodb.com" in ollama_agent.answer_by_number(f"link {n}", items, db_path=str(writable), lang="es")
    out = ollama_agent.answer_by_number(f"{n} el viernes, {m} ya terminé", items, db_path=str(writable), lang="es")
    assert "te lo recuerdo" in out and "no lo vuelvo a mostrar" in out
    assert ollama_agent.answer_by_number("qué hice ayer?", items, db_path=str(writable), lang="es") is None
    with open_graph(writable, read_only=True) as g:
        sites = {h["site"]: h for h in g.open_loops(kind="course", now=now)["recent_in_history"]}
    assert sites["mongodb.com"]["known"] and "codigofacilito.com" not in sites


def test_number_replies_from_a_real_session(writable):
    """The exact replies from a real run: a typo, a correction, two items at once, a weekday."""
    import ollama_agent
    now = time.time()
    urls = [f"https://site{i}.example.edu/course/{i}" for i in range(1, 5)]
    with open_graph(writable) as g:
        for i, u in enumerate(urls, 1):
            g.run("MERGE (p:Page {url: $u}) SET p.title = $t, p.domain = $d, p.last_visit = $ts",
                  {"u": u, "t": f"Course {i}", "d": u.split("/")[2], "ts": int(now - 60 * i)})
    items = [{"title": f"Course {i}", "url": u, "name": "X"} for i, u in enumerate(urls, 1)]
    st: dict = {}
    ask = lambda txt: ollama_agent.answer_by_number(txt, items, db_path=str(writable), lang="es", state=st)

    assert "terminado" in ask("3 ya la temriné")                       # typo still means done
    out = ask("me equivoqué, la 3 aun no la he iniciado")              # correction undoes it
    assert "deshecho" in out
    out = ask("la 1 y la 2 son las mismas, ya la terminé")             # one action for both
    assert out.count("terminado") == 2
    assert "recuerdo" in ask("la 4 la inicio el viernes")              # weekday -> reminder, not a note
    assert ask("qué hice ayer?") is None and ask("en 3 días") is None   # not about list items
    assert ask("dame el top 3 de dominios") is None
    with open_graph(writable, read_only=True) as g:
        ann = g.annotations_for(urls)
    assert "done" not in ann.get(urls[2], {}).get("tags", [])
    assert "done" in ann[urls[0]]["tags"] and "done" in ann[urls[1]]["tags"]


def test_threads_group_pending_tabs_by_graph_paths(writable):
    """Seven pending tabs are two threads + loose ends: only a path query over the graph can see it."""
    now = time.time()
    urls = {
        "https://devpost.com/software/browsergraph/submit": "Submit your project – Relate Hackathon | Devpost",
        "https://stackoverflow.com/questions/2740806/python-sqlite-database-is-locked": "Python SQLite: database is locked",
        "https://relatedb.ai/docs/cypher": "Cypher support - Relate docs",
        "https://graphacademy.neo4j.com/courses/neo4j-certification/module-3": "Neo4j Certified Professional – Módulo 3",
        "https://www.youtube.com/watch?v=gr4ph-db": "Graph databases in 10 minutes - YouTube",
        "https://arxiv.org/abs/2603.00123": "[2603.00123] Hierarchical graphs for vector search",
    }
    with open_graph(writable) as g:
        g.save_tabs([{"url": u, "title": t, "lastAccessed": (now - 3600) * 1000} for u, t in urls.items()], now=now)
        res = g.loop_threads(lang="es")
        groups = sorted(sorted(x["url"] for x in t["items"]) for t in res["threads"])
        assert groups == [
            sorted(list(urls)[:3]),          # hackathon: SQLite lock -> search -> Relate blog -> Devpost -> Cypher
            sorted(list(urls)[3:5]),         # Neo4j certification -> video
        ]
        assert [x["url"] for x in res["standalone"]] == ["https://arxiv.org/abs/2603.00123"]
        hack = next(t for t in res["threads"] if len(t["items"]) == 3)
        assert hack["name"].startswith("Relate Hackathon")
        chain = max(hack["links"], key=lambda l: len(l["through"]))["through"]
        assert any(x.startswith("🔍 sqlite alternative") for x in chain)
        assert res["summary"].startswith("6 pendientes") and "2 hilos" in res["summary"]

        # A hub (homepage linking to 40 pages) must NOT glue two unrelated tabs into one thread.
        hub, a, b = "https://portal.example.com/", "https://portal.example.com/a", "https://portal.example.com/b"
        g.run("UNWIND $u AS u MERGE (:Page {url: u, title: u, domain: 'portal.example.com'})",
              {"u": [hub, a, b] + [f"{hub}x{i}" for i in range(40)]})
        g.run("MATCH (h:Page {url: $h}) UNWIND $u AS u MATCH (p:Page {url: u}) "
              "MERGE (h)-[:NAVIGATED_TO {visit_id: -1, timestamp: 0}]->(p)",
              {"h": hub, "u": [a, b] + [f"{hub}x{i}" for i in range(40)]})
        g.save_tabs([{"url": u, "title": u, "lastAccessed": (now - 60) * 1000} for u in (a, b)], now=now)
        res = g.loop_threads()
        assert not any({a, b} <= {x["url"] for x in t["items"]} for t in res["threads"])
        assert {a, b} <= {x["url"] for x in res["standalone"]}


def test_incremental_sync_reads_only_new_searches(tmp_path):
    """A no-op resync must not re-merge every omnibox term, but a NEW search must still arrive."""
    import sqlite3
    hist = _make_history(tmp_path / "History")
    db = tmp_path / "g.rl"
    first = sync(db, history_path=hist, log=lambda _: None)
    again = sync(db, history_path=hist, log=lambda _: None)
    assert sum(r.searches for r in again) == 0 < sum(r.searches for r in first)
    con = sqlite3.connect(hist)
    t = con.execute("SELECT max(visit_time) FROM visits").fetchone()[0] + 1_000_000
    url = "https://www.google.com/search?q=relate+threads"
    uid = con.execute("INSERT INTO urls(url,title,last_visit_time) VALUES (?,?,?)",
                      (url, "relate threads - Google Search", t)).lastrowid
    con.execute("INSERT INTO visits(url,visit_time,from_visit,transition) VALUES (?,?,0,5)", (uid, t))
    con.execute("INSERT INTO keyword_search_terms VALUES (2,?,?,?)", (uid, "relate threads", "relate threads"))
    con.commit(); con.close()
    third = sync(db, history_path=hist, log=lambda _: None)
    assert sum(r.searches for r in third) == 1
    with open_graph(db, read_only=True) as g:
        assert g.run("MATCH (s:Search {term: 'relate threads'})-[:RESULTED_IN]->(p:Page) RETURN p.url AS u")[0]["u"] == url


def test_pinned_tabs_searches_and_logins_are_not_pending(writable):
    now = time.time()
    tabs = [
        {"url": "https://neo4j.com/", "title": "Neo4j Graph Intelligence Platform", "pinned": True},
        {"url": "https://www.google.com/search?q=partes", "title": "partes - Google Search"},
        {"url": "https://www.linkedin.com/login", "title": "Iniciar sesión o registrarse | LinkedIn"},
        {"url": "https://www.linkedin.com/jobs/view/42", "title": "Data Engineer | LinkedIn"},
        {"url": "https://www.youtube.com/watch?v=gr4ph-db", "title": "Graph databases in 10 minutes - YouTube"},
    ]
    with open_graph(writable) as g:
        g.save_tabs([{**t, "lastAccessed": (now - 5 * 86400) * 1000} for t in tabs], now=now)
        pending = {x["url"] for x in g.open_loops(now=now)["loops"]}
        nudged = {n.get("url") for n in g.due_nudges(now=now, mark=False, max_items=10)}
    assert pending == {"https://www.linkedin.com/jobs/view/42", "https://www.youtube.com/watch?v=gr4ph-db"}
    assert "https://neo4j.com/" not in nudged and "https://www.google.com/search?q=partes" not in nudged


def test_resume_candidates_group_sessions_by_topic_and_say_where_it_stopped(demo, writable):
    """Searches that share words form one topic; a topic worked on over several days and left for a day or more is offered."""
    with open_graph(demo, read_only=True) as g:
        res = g.resume_candidates(limit=6)
        es = g.resume_candidates(limit=2, lang="es")
    by = {c["topic"]: c for c in res["candidates"]}
    ml, en = by["types of machine learning"], by["english lessons"]
    assert ml["working_days"] == en["working_days"] == 3 and ml["sessions"] == 3
    assert ml["left_off_at"]["title"].startswith("Part 2: Kinds of RL Algorithms")
    assert en["left_off_at"]["title"] == "Unit 12 - BBC Learning English"
    assert [p["title"] for p in en["last_pages"]][-1] == "Unit 12 - BBC Learning English"   # search pages never count as "where it stopped"
    assert res["ask"].startswith("Want to pick up «")
    # one-off looks (a single short session) are not offered; the single deep session about HNSW is
    assert "relate cypher shortestpath" not in by and "etb" not in by
    # a saved tab counts as pending for a topic only when it shares 2+ words with it
    with open_graph(writable) as g:
        g.save_tabs([{"url": "https://stackoverflow.com/q/1", "title": "Python SQLite: database is locked"},
                     {"url": "https://example.com/graphs", "title": "Graph databases in 10 minutes"}])
        got = {c["topic"]: c for c in g.resume_candidates(limit=6)["candidates"]}
    assert [p["title"] for p in got["sqlite database is locked python"]["pending_tabs"]] == ["Python SQLite: database is locked"]
    assert es["ask"].startswith("¿Quieres retomar «") and "días" in es["candidates"][0]["summary"]


# ------------------------------------------- AI threads, long URLs, snapshots ----

AI_MODE = ("https://www.google.com/search?q=" + "hnsw+index+tuning+" * 30 + "&oq=hnsw&sourceid=chrome&udm=50"
           "&mtid=MT123&mstk=" + "A" * 3000 + "&ved=" + "v" * 800)
CHATGPT = "https://chatgpt.com/c/6a1b2c3d-0000-4000-8000-123456789abc"


def test_ai_threads_are_recognised_and_not_noise():
    import loops
    for u in (AI_MODE, CHATGPT, "https://chatgpt.com/g/g-abc/c/123", "https://claude.ai/chat/9f1c-22",
              "https://gemini.google.com/app/abc123", "https://www.perplexity.ai/search/what-is-hnsw-x1"):
        assert loops.is_ai_thread(u), u
        assert not loops.is_tab_noise({"url": u, "title": "Sign in"}), u
        assert loops.classify(u, "Curso de Python – Módulo 2") == "research"      # titles never win
    assert loops.is_tab_noise({"url": CHATGPT, "pinned": True})
    for u in ("https://www.google.com/search?q=hnsw", "https://www.perplexity.ai/search?q=hnsw",
              "https://claude.ai/new", "https://gemini.google.com/app", "https://chatgpt.com/"):
        assert not loops.is_ai_thread(u), u
    assert loops.is_search_page("https://www.google.com/search?q=hnsw") and not loops.is_search_page(AI_MODE)


def test_shorten_url_caps_bytes_and_keeps_ai_mode_params():
    import urlkey
    from urllib.parse import parse_qs, urlsplit
    short = "https://example.com/a?b=1"
    assert urlkey.shorten_url(short) == short
    key = urlkey.shorten_url(AI_MODE)
    assert len(key.encode()) <= urlkey.MAX_KEY_BYTES and "#trunc=" in key
    q = parse_qs(urlsplit(key).query)
    assert q["udm"] == ["50"] and q["mtid"] == ["MT123"] and q["mstk"] == ["A" * 3000]
    assert urlkey.shorten_url(AI_MODE) == key                                    # stable
    huge = "https://www.google.com/imghp?q=" + "é" * 20000
    k2 = urlkey.shorten_url(huge)
    assert len(k2.encode()) <= urlkey.MAX_KEY_BYTES and k2.encode().decode("utf-8")
    giant_token = AI_MODE.replace("A" * 3000, "A" * 6000)                        # mstk alone can't fit: generic cut
    assert len(urlkey.shorten_url(giant_token).encode()) <= urlkey.MAX_KEY_BYTES
    import sync as sync_mod
    assert sync_mod.safe_url(AI_MODE) == key                                     # history and tabs share one key


def test_save_tabs_survives_giant_urls_and_closes_only_what_it_can_reopen(writable):
    now = time.time()
    giant = "https://www.google.com/imghp?q=" + "x" * 40000
    secret = "https://example.com/a?token=abc&q=" + "y" * 5000
    tabs = [{"url": u, "title": t} for u, t in
            [("https://www.udemy.com/course/x", "x"), (giant, "images"), (AI_MODE, "AI Mode"), (secret, "secret")]]
    with open_graph(writable) as g:
        res = g.save_tabs(tabs, close=True, now=now)
        loops_ = {x["id"]: x for x in g.open_loops(now=now, history_days=0)["loops"]}
    assert "https://www.udemy.com/course/x" in res["saved"]
    assert AI_MODE in res["saved"] and giant in res["saved"]         # exact URLs, so the extension can match its tabs
    assert secret not in res["saved"]                                 # redacted -> cannot be reopened intact
    ai = next(x for x in loops_.values() if x["kind"] == "research" and "mtid=MT123" in x["url"])
    assert ai["url"] == AI_MODE.split("#")[0]                        # the popup reopens the exact URL


def test_snapshot_is_opt_in_sanitized_and_searchable(writable, monkeypatch, tmp_path):
    import privacy
    monkeypatch.setenv("ORGAN_PRIVACY_CONFIG", str(tmp_path / "none.json"))
    now = time.time()
    text = ("Q: how does HNSW pick entry points?\nA: it descends from the top layer.\n"
            "my key sk-ant-" + "a" * 30 + " mail me at alex@example.com​\n" + "filler line\n" * 2000)
    snap = {"text": text}
    with open_graph(writable) as g:
        # without capture=True (background snapshot) nothing is stored
        assert g.save_tabs([{"url": CHATGPT, "title": "HNSW chat", "snapshot": snap}], now=now)["snapshots"] == []
        assert g.get_snapshot(CHATGPT).get("error")
        # not an AI thread, or a blocked domain: refused even with capture=True
        r = g.save_tabs([{"url": "https://example.com/x", "title": "x", "snapshot": snap},
                         {"url": "https://www.paypal.com/c/1", "title": "p", "snapshot": snap}], now=now, capture=True)
        assert r["snapshots"] == []
        r = g.save_tabs([{"url": CHATGPT, "title": "HNSW chat", "snapshot": snap}], close=True, now=now, capture=True)
        assert r["snapshots"] == [CHATGPT] and CHATGPT in r["saved"]
        got = g.get_snapshot(CHATGPT)["snapshot"]
        assert got["untrusted"] and got["truncated"] and len(got["text"].encode()) <= privacy.MAX_SNAPSHOT_BYTES
        assert "sk-ant" not in got["text"] and "alex@example.com" not in got["text"] and "​" not in got["text"]
        assert "entry points" in got["text"]
        # one snapshot per page: saving again replaces it
        g.save_tabs([{"url": CHATGPT, "title": "HNSW chat", "snapshot": {"text": "second version about ef_search"}}],
                    now=now + 5, capture=True)
        assert "second version" in g.get_snapshot(CHATGPT)["snapshot"]["text"]
        assert g.run("MATCH (n:Note {kind: 'snapshot'}) RETURN count(n) AS n")[0]["n"] == 1
        # recall finds it by what it says, with an excerpt only; the popup context never shows it as a note
        hits = g.recall("ef_search")["items"]
        assert hits and hits[0]["snapshot"]["excerpt"].count("ef_search") and "text" not in hits[0]["snapshot"]
        assert hits[0]["notes"] == []
        ctx = g.open_loops(now=now + 9, history_days=0)["loops"]
        assert all("agent_memory" not in x["context"] for x in ctx)
        # trace_research_session seeds from the thread text and points to the full text
        m = g.trace_research_session("ef_search")["matches"]
        assert m and m[0]["page"]["url"] == CHATGPT and m[0]["saved_thread_text"]["chars"] > 0
        # the user can delete it like any note
        sid = hits[0]["snapshot"]["id"]
        assert g.forget(note_id=sid)["removed_notes"] == 1 and g.get_snapshot(CHATGPT).get("error")


def test_snapshot_sanitizer_keeps_opening_and_latest_part():
    import privacy
    body = "FIRST " + "x " * 20000 + " LAST"
    out, cut = privacy.sanitize_snapshot(body, 8192)
    assert cut and len(out.encode()) <= 8192 and out.startswith("FIRST") and out.endswith("LAST")
    assert privacy.sanitize_snapshot("  ", 8192) == ("", False)


def test_bridge_returns_json_error_instead_of_dropping_the_connection(writable, monkeypatch):
    import http.client
    import threading
    from http.server import HTTPServer

    import db
    import server
    monkeypatch.setattr(db.Graph, "save_tabs", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    server._State.db = str(writable)
    httpd = HTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        c.request("POST", "/tabs", body=b'{"tabs": []}', headers={"X-BrowserGraph": "1", "Content-Type": "application/json"})
        r = c.getresponse()
        assert r.status == 500 and b"internal error" in r.read()
    finally:
        httpd.shutdown()


def test_sessions_stay_separate_across_browser_profiles(tmp_path):
    """Two Chrome profiles browsing at the exact same minute must produce separate sessions and trails."""
    import db
    now = 1_760_000_000
    store = tmp_path / "profiles.rl"
    with db.open_graph(store) as g:
        g.upsert_pages([
            {"url": "https://docs.work.io/a", "title": "Work A", "domain": "docs.work.io", "last_visit": now},
            {"url": "https://docs.work.io/b", "title": "Work B", "domain": "docs.work.io", "last_visit": now + 10},
            {"url": "https://shop.home.io/a", "title": "Home A", "domain": "shop.home.io", "last_visit": now + 5},
            {"url": "https://shop.home.io/b", "title": "Home B", "domain": "shop.home.io", "last_visit": now + 15},
            {"url": "https://shared.example.com/", "title": "Shared", "domain": "shared.example.com", "last_visit": now + 20},
        ])
        g.upsert_navigations([
            {"src": "https://docs.work.io/a", "dst": "https://docs.work.io/b", "visit_id": "chrome:Profile 4:1",
             "profile": "chrome:Profile 4", "timestamp": now + 10, "transition": "link"},
            {"src": "https://docs.work.io/b", "dst": "https://shared.example.com/", "visit_id": "chrome:Profile 4:2",
             "profile": "chrome:Profile 4", "timestamp": now + 20, "transition": "link"},
            {"src": "https://shop.home.io/a", "dst": "https://shop.home.io/b", "visit_id": "chrome:Default:1",
             "profile": "chrome:Default", "timestamp": now + 15, "transition": "link"},
            {"src": "https://shared.example.com/", "dst": "https://shop.home.io/b", "visit_id": "chrome:Default:2",
             "profile": "chrome:Default", "timestamp": now + 25, "transition": "link"},
        ])
        g.set_last_visit_id("chrome:Profile 4", 2, now + 30, label="Work")
        g.set_last_visit_id("chrome:Default", 2, now + 30, label="Personal")

        tl = g.timeline(start=db.iso(now - 60), end=db.iso(now + 120), limit=10)
        assert tl["sessions_found"] == 2
        assert set(tl["profiles"]) == {"Work", "Personal"}
        by_prof = {s["profile"]: s for s in tl["sessions"]}
        assert all("home.io" not in p["url"] for p in by_prof["Work"]["pages"])
        assert all("work.io" not in p["url"] for p in by_prof["Personal"]["pages"])

        only_work = g.timeline(start=db.iso(now - 60), end=db.iso(now + 120), profile="Work")
        assert only_work["sessions_found"] == 1
        assert only_work["sessions"][0]["profile"] == "Work"

        # Multi-hop trail to Home B must NOT cross from Work (Profile 4) into Personal (Default) via Shared.
        traced = g.trace_research_session("Home B", limit=1)
        came_urls = {p["url"] for t in traced["matches"][0]["came_from"] for p in t["pages"]}
        assert "https://docs.work.io/b" not in came_urls

        # Viewer export also keeps the two profiles in distinct stories.
        exp = g.export_graph()
        assert exp["sessions_shown"] == 2
        stories_by_prof = {n["profile"]: n["story"] for n in exp["nodes"]}
        assert stories_by_prof["Work"] != stories_by_prof["Personal"]


def test_saved_tabs_are_isolated_per_extension_profile(tmp_path):
    """Saving/listing tabs in Chrome profile B must never show or mark gone tabs from profile A."""
    import db
    now = 1_760_000_000
    store = tmp_path / "tabs_profiles.rl"
    with db.open_graph(store) as g:
        g.save_tabs([
            {"url": "https://graphacademy.neo4j.com/courses/neo4j-certification/", "title": "Neo4j Cert", "lastAccessed": now},
        ], close=False, now=now, profile="ext:work01")
        # Saving in a second profile must not mark profile 1's open tab as 'gone'.
        res_b = g.save_tabs([
            {"url": "https://www.ebay.com/itm/999", "title": "Headphones - eBay", "lastAccessed": now + 10},
        ], close=False, now=now + 10, profile="ext:pers02")
        assert res_b["closed_by_hand"] == 0

        loops_work = g.open_loops(profile="ext:work01", history_days=0, now=now + 60)
        loops_pers = g.open_loops(profile="ext:pers02", history_days=0, now=now + 60)
        loops_all = g.open_loops(history_days=0, now=now + 60)

        assert [l["domain"] for l in loops_work["loops"]] == ["graphacademy.neo4j.com"]
        assert [l["domain"] for l in loops_pers["loops"]] == ["ebay.com"]
        assert len(loops_all["loops"]) == 2
        assert loops_all["by_profile"] == {"ext:work01": 1, "ext:pers02": 1}


def test_read_profile_labels_and_backfill(tmp_path):
    """Local State labels are human-readable (never emails) and legacy edges backfill profile from visit_id."""
    import json
    import db
    import sync

    (tmp_path / "Local State").write_text(json.dumps({
        "profile": {"info_cache": {
            "Default": {"name": "Alex", "user_name": "alex@gmail.com"},
            "Profile 4": {"name": "Alex", "user_name": "work@company.com"},
            "Profile 7": {"name": "Estudio"},
            "Profile 9": {"name": "secret@corp.com"},
        }}
    }))
    labels = sync.read_profile_labels(tmp_path)
    assert labels["Default"] == "Alex (Default)"
    assert labels["Profile 4"] == "Alex (Profile 4)"
    assert labels["Profile 7"] == "Estudio"
    assert "Profile 9" not in labels  # email-looking names are never exposed

    store = tmp_path / "legacy.rl"
    with db.open_graph(store) as g:
        g.upsert_pages([
            {"url": "https://a.example/", "title": "A", "domain": "a.example", "last_visit": 1000},
            {"url": "https://b.example/", "title": "B", "domain": "b.example", "last_visit": 1010},
        ])
        # Legacy edge inserted without explicit `profile` property
        g.upsert_navigations([
            {"src": "https://a.example/", "dst": "https://b.example/", "visit_id": "chrome:Profile 4:42",
             "profile": "", "timestamp": 1010, "transition": "link"},
        ])
        assert g.backfill_profiles() == 1
        assert g.backfill_profiles() == 0
        row = g.run("MATCH ()-[e:NAVIGATED_TO {visit_id: 'chrome:Profile 4:42'}]->() RETURN e.profile AS p")[0]
        assert row["p"] == "chrome:Profile 4"


def test_extension_profile_matches_chrome_profile_via_graph(tmp_path):
    """An extension profile (`ext:...`) automatically resolves to its Chrome account via shared pages in the graph,
    while keeping extension queries strictly isolated and distinguishing history vs open/parked tabs."""
    import db
    now = 1_760_000_000
    store = tmp_path / "ext_match.rl"
    with db.open_graph(store) as g:
        g.upsert_pages([
            {"url": "https://studio.tripo3d.ai/a", "title": "Tripo A", "domain": "studio.tripo3d.ai", "last_visit": now},
            {"url": "https://studio.tripo3d.ai/b", "title": "Tripo B", "domain": "studio.tripo3d.ai", "last_visit": now + 10},
        ])
        g.upsert_navigations([
            {"src": "https://studio.tripo3d.ai/a", "dst": "https://studio.tripo3d.ai/b",
             "visit_id": "chrome:Profile 14:1", "profile": "chrome:Profile 14", "timestamp": now + 10, "transition": "link"},
        ])
        g.set_last_visit_id("chrome:Profile 14", 1, now + 20, label="Oblea")
        g.save_tabs([
            {"url": "https://studio.tripo3d.ai/b", "title": "Tripo B", "lastAccessed": now + 30},
        ], close=True, now=now + 30, profile="ext:aaa111")

        # Graph infers ext:aaa111 -> chrome:Profile 14 (Oblea)
        profs = {p["id"]: p for p in g.profiles()}
        assert profs["chrome:Profile 14"]["label"] == "Oblea"
        assert profs["chrome:Profile 14"]["parked_tabs"] == 1
        assert profs["chrome:Profile 14"]["open_tabs"] == 0
        assert "ext:aaa111" in profs["chrome:Profile 14"]["extension_profiles"]

        # MCP lookup by human account name finds the parked tab and reports source + counts clearly.
        by_name = g.open_loops(profile="Oblea", history_days=0, now=now + 60)
        assert by_name["source"] == "extension_tabs"
        assert by_name["open_tabs_count"] == 0
        assert by_name["parked_tabs_count"] == 1
        assert by_name["loops"][0]["profile"] == "Oblea"

        # Another Chrome extension profile remains strictly isolated.
        other_ext = g.open_loops(profile="ext:bbb222", history_days=0, now=now + 60)
        assert other_ext["loops"] == []

        # Timeline explicitly labels its source as browsing_history.
        tl = g.timeline(start=db.iso(now - 60), end=db.iso(now + 120), profile="Oblea")
        assert tl["source"] == "browsing_history"


def test_save_tabs_skips_blocked_domains_and_does_not_close_them(writable):
    """The shield also covers saved tabs: a password manager or bank tab is never stored, and stays open."""
    with open_graph(writable) as g:
        res = g.save_tabs([{"url": "https://paypal.com/myaccount/summary", "title": "PayPal: summary"},
                           {"url": "https://example.com/article", "title": "An article"}], close=True)
        assert res["blocked"] == 1 and res["saved"] == ["https://example.com/article"]
        stored = g.run("MATCH (t:Tab) RETURN t.url AS u")
        assert [r["u"] for r in stored] == ["https://example.com/article"]


def test_visits_that_start_a_chain_are_kept_and_shown(demo, writable):
    """A new tab / typed URL / link from an extension has no previous page: it is still activity."""
    with open_graph(demo, read_only=True) as g:
        assert g.run("MATCH ()-[o:OPENED]->() RETURN count(o) AS n")[0]["n"] > 0
        assert not any("#" in p.get("id", "") for p in g.profiles())       # bookkeeping is not a profile
    now = int(time.time())
    with open_graph(writable) as g:
        g.upsert_pages([{"url": "https://elevenlabs.io/app/sound-effects", "title": "Sound Effects | ElevenLabs",
                         "domain": "elevenlabs.io", "last_visit": now - 60}])
        g.upsert_opens([{"url": "https://elevenlabs.io/app/sound-effects", "visit_id": "chrome:Default:999999",
                         "profile": "chrome:Default", "timestamp": now - 60, "transition": "link"}])
        tl = g.timeline(start="10m", end="now")
        exported = g.export_graph()
    assert any(p["url"].startswith("https://elevenlabs.io") for s in tl["sessions"] for p in s["pages"])
    assert any((n.get("url") or "").startswith("https://elevenlabs.io") for n in exported["nodes"])


def test_purge_blocked_removes_pages_tabs_and_notes_of_blocked_domains(writable):
    from privacy import load_policy
    with open_graph(writable) as g:
        g.save_tabs([{"url": "https://mail.google.com/mail/u/0/#inbox", "title": "Inbox"},
                     {"url": "https://example.com/a", "title": "A"}])
        g.upsert_pages([{"url": "http://localhost:3000/", "title": "dev", "domain": "localhost:3000", "last_visit": 1}])
        pol = dict(load_policy(), blocked_domains=["mail.google.com"])
        res = g.purge_blocked(pol)
        left = {r["d"] for r in g.run("MATCH (p:Page) RETURN DISTINCT p.domain AS d")}
        tabs = [r["u"] for r in g.run("MATCH (t:Tab) RETURN t.url AS u")]
    assert "mail.google.com" in res["domains"] and "localhost:3000" in res["domains"] and res["tabs"] >= 1
    assert "mail.google.com" not in left and "localhost:3000" not in left and "example.com" in left
    assert all("mail.google.com" not in u for u in tabs)


def test_forget_site_previews_then_deletes_only_with_the_code(writable):
    with open_graph(writable) as g:
        g.save_tabs([{"url": "https://mail.google.com/mail/u/0/#inbox", "title": "Inbox"},
                     {"url": "https://example.com/a", "title": "A"}])
        g.upsert_pages([{"url": "https://mail.google.com/mail/u/0/", "title": "Inbox", "domain": "mail.google.com",
                         "last_visit": 5}])
        assert "error" in g.forget_site("com") and "error" in g.forget_site("com.co")
        pre = g.forget_site("https://www.mail.google.com/x")
        assert pre["site"] == "mail.google.com" and pre["would_delete"]["saved_tabs"] == 1 and pre["confirm"]
        assert "deleted" not in g.forget_site("mail.google.com", confirm="nope")          # wrong code: preview again
        assert g.run("MATCH (p:Page {domain:'mail.google.com'}) RETURN count(p) AS n")[0]["n"] > 0
        done = g.forget_site("mail.google.com", confirm=pre["confirm"])
        assert done["deleted"]["pages"] >= 1
        assert g.run("MATCH (p:Page {domain:'mail.google.com'}) WHERE p.forgotten IS NULL RETURN count(p) AS n")[0]["n"] == 0
        assert g.run("MATCH (p:Page {domain:'example.com'}) RETURN count(p) AS n")[0]["n"] == 1
        assert g.forget_site("mail.google.com").get("nothing_stored")


def test_browser_commands_queue_take_once_and_report(writable, monkeypatch):
    import mcp_server
    monkeypatch.setattr(mcp_server, "open_graph", lambda read_only=True: open_graph(writable, read_only=read_only))
    assert "error" in mcp_server.open_pages(["javascript:alert(1)", "file:///etc/passwd"])
    q = mcp_server.open_pages(["https://example.com/a", "https://example.com/a", "https://example.com/b"], title="X")
    assert q["pages"] == 2
    assert "error" in mcp_server.clear_chrome_history(domains=["com"])
    c = mcp_server.clear_chrome_history(domains=["https://www.mail.google.com/"], profile="Profile 99")
    assert c["domains"] == ["mail.google.com"] and c["needs_user_confirmation"]
    with open_graph(writable) as g:
        got = g.take_commands("ext:abc")                  # the clear_history one is for another profile
        assert [x["action"] for x in got] == ["open"] and got[0]["urls"] == ["https://example.com/a", "https://example.com/b"]
        assert g.take_commands("ext:abc") == []           # taken only once
        assert g.finish_command(got[0]["id"], "done", {"opened": 2})["ok"]
        assert g.recent_commands()[1]["status"] == "done" or g.recent_commands()[0]["status"] == "done"


def test_reinstalled_extension_can_adopt_its_old_tabs_and_last_batch(writable):
    with open_graph(writable) as g:
        g.save_tabs([{"url": "https://example.com/a", "title": "A", "pinned": False, "wasPinned": True, "lastAccessed": int(time.time() * 1000) - 3_600_000},
                     {"url": "https://example.com/b", "title": "B"}], close=True, profile="ext:old")
        assert g.last_closed_batch("ext:new") == {}
        assert g.adoptable_tabs("ext:new") == []                       # ext:old is still reporting: not offered
        g.run("MATCH (t:Tab {profile: 'ext:old'}) SET t.last_seen = 0")
        offer = g.adoptable_tabs("ext:new")
        assert offer and offer[0]["from"] == "ext:old" and offer[0]["tabs"] == 2
        assert "error" in g.adopt_tabs("ext:new", "ext:new")
        assert g.adopt_tabs("ext:new", "ext:old")["adopted"] == 2
        batch = g.last_closed_batch("ext:new")
        assert {i["url"] for i in batch["items"]} == {"https://example.com/a", "https://example.com/b"}
        assert [i["pinned"] for i in batch["items"] if i["url"].endswith("/a")] == [True]
        assert g.adoptable_tabs("ext:new") == []


def test_forget_site_handles_local_files(writable):
    with open_graph(writable) as g:
        g.upsert_pages([{"url": "file:///Users/x/demo/index.html", "title": "demo", "domain": "", "last_visit": 5}])
        pre = g.forget_site("file")
        assert pre["site"] == "file:" and pre["would_delete"]["pages"] == 1
        assert g.forget_site("file", confirm=pre["confirm"])["deleted"]["pages"] == 1
        assert g.run("MATCH (p:Page) WHERE p.url STARTS WITH 'file:' RETURN count(p) AS n")[0]["n"] == 0


def test_forget_site_keeps_a_trace_for_downloads_and_links(writable):
    """Forgetting Gmail removes each email's page but a file still says it came from Gmail."""
    with open_graph(writable) as g:
        g.upsert_pages([{"url": "https://mail.google.com/mail/u/0/#inbox/123", "title": "Invoice from ACME", "domain": "mail.google.com", "last_visit": 50},
                        {"url": "https://example.com/start", "title": "Start", "domain": "example.com", "last_visit": 40}])
        g.upsert_navigations([{"src": "https://example.com/start", "dst": "https://mail.google.com/mail/u/0/#inbox/123",
                               "visit_id": "chrome:Default:777", "profile": "chrome:Default", "timestamp": 45, "transition": "link"}])
        g.upsert_files([{"uid": "f-acme", "filename": "acme.pdf", "path": "/tmp/acme.pdf", "mime_type": "application/pdf",
                         "downloaded_at": 51, "source_url": "https://mail.google.com/x"}])
        g.upsert_downloads([{"page_url": "https://mail.google.com/mail/u/0/#inbox/123", "uid": "f-acme", "timestamp": 51, "profile": "chrome:Default"}])
        pre = g.forget_site("mail.google.com")
        assert "forgotten" in pre["keeps"]
        g.forget_site("mail.google.com", confirm=pre["confirm"])
        titles = [r["t"] for r in g.run("MATCH (p:Page) WHERE p.domain = 'mail.google.com' RETURN p.title AS t")]
        assert titles == ["mail.google.com · forgotten"]                     # no email titles left
        src = g.run("MATCH (p:Page)-[:DOWNLOADED]->(:File {uid: 'f-acme'}) RETURN p.title AS t")
        assert [r["t"] for r in src] == ["mail.google.com · forgotten"]       # the file still knows where it came from
        assert g.run("MATCH (:Page {url: 'https://example.com/start'})-[:NAVIGATED_TO]->(z:Page) RETURN z.title AS t")[0]["t"].endswith("forgotten")
        assert g.run("MATCH (z:Page {forgotten: true})-[:TAGGED]->(:Tag {name: 'forgotten'}) RETURN count(z) AS n")[0]["n"] == 1
        again = g.forget_site("mail.google.com")                              # the placeholder itself is not "stored data"
        assert again.get("nothing_stored")


def test_same_url_in_two_accounts_keeps_each_title_and_profile_filter(tmp_path):
    """mail.google.com/mail/u/0/ is one URL for every account: each profile must see its own title."""
    import time as _t
    now = int(_t.time())
    inbox = "https://mail.google.com/mail/u/0/"
    with open_graph(tmp_path / "two.rl") as g:
        g.upsert_pages([{"url": inbox, "title": "Inbox - b@example.com", "domain": "mail.google.com", "last_visit": now}])
        g.upsert_opens([
            {"url": inbox, "visit_id": "chrome:Profile 1:1", "profile": "chrome:Profile 1", "title": "Inbox - a@example.com",
             "timestamp": now - 7200, "transition": "typed"},
            {"url": inbox, "visit_id": "chrome:Profile 2:1", "profile": "chrome:Profile 2", "title": "Inbox - b@example.com",
             "timestamp": now - 60, "transition": "typed"},
        ])
        one = g.export_graph(profile="chrome:Profile 1")
        both = g.export_graph()
    blob_one, blob_both = str(one), str(both)
    assert "a@example.com" in blob_one and "b@example.com" not in blob_one
    assert "a@example.com" in blob_both and "b@example.com" in blob_both
