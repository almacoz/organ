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
    assert res["sessions_found"] == 6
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
    # 7 recent sessions + the 40-day-old visit of the same Relate pages, kept apart
    assert d["sessions_shown"] == 8 == len(set(story_of.values()))
    assert any(n["title"].startswith('🔍 "') for n in d["nodes"])


def test_export_keeps_navigation_when_downloads_dominate(demo):
    """Regression: downloads used to eat the whole node budget, leaving zero NAVIGATED_TO edges."""
    with open_graph(demo, read_only=True) as g:
        d = g.export_graph(max_pages=40, max_files=2)
    kinds = {e["kind"] for e in d["edges"]}
    assert "NAVIGATED_TO" in kinds
    assert sum(n["kind"] == "file" for n in d["nodes"]) <= 2


def test_demo_script_runs_and_highlights(writable):
    from agent_trace import DEMO_SCRIPT, run_demo_script
    trace = run_demo_script(open_graph, writable)
    assert len(trace["steps"]) == len(DEMO_SCRIPT)
    assert not [s for s in trace["steps"] if s["lines"][0].startswith("⚠")]
    with_keys = [s for s in trace["steps"] if s["highlight"]]
    assert len(with_keys) >= 7
    # the note saved in step 3 comes back in step 4 ("new conversation")
    assert any("WAL" in line for line in trace["steps"][3]["lines"])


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
