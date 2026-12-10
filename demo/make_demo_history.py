"""
make_demo_history.py - build a FAKE Chrome-style `History` SQLite file.

Lets you try BrowserGraph (and lets judges/CI run it) without touching a real browser
profile. Uses the real Chromium table/column names for the parts BrowserGraph reads.

    python demo/make_demo_history.py                 # small, hand-written scenario
    python demo/make_demo_history.py --noise 50000   # + random browsing, for a perf test
    python cli.py sync --history-path demo/demo_History
"""
from __future__ import annotations

import argparse
import random
import sqlite3
import time
from pathlib import Path

EPOCH = 11_644_473_600
LINK, TYPED, GENERATED, SUBFRAME = 0, 1, 5, 3

SCHEMA = """
CREATE TABLE urls(id INTEGER PRIMARY KEY AUTOINCREMENT, url LONGVARCHAR, title LONGVARCHAR,
  visit_count INTEGER DEFAULT 0, typed_count INTEGER DEFAULT 0, last_visit_time INTEGER, hidden INTEGER DEFAULT 0);
CREATE TABLE visits(id INTEGER PRIMARY KEY, url INTEGER NOT NULL, visit_time INTEGER NOT NULL,
  from_visit INTEGER, transition INTEGER DEFAULT 0, segment_id INTEGER, visit_duration INTEGER DEFAULT 0);
CREATE TABLE downloads(id INTEGER PRIMARY KEY, guid VARCHAR, current_path LONGVARCHAR, target_path LONGVARCHAR,
  start_time INTEGER, end_time INTEGER, received_bytes INTEGER, total_bytes INTEGER, state INTEGER,
  referrer VARCHAR, tab_url VARCHAR, tab_referrer_url VARCHAR, mime_type VARCHAR(255));
CREATE TABLE downloads_url_chains(id INTEGER NOT NULL, chain_index INTEGER NOT NULL, url LONGVARCHAR NOT NULL,
  PRIMARY KEY (id, chain_index));
CREATE TABLE keyword_search_terms(keyword_id INTEGER NOT NULL, url_id INTEGER NOT NULL,
  term LONGVARCHAR NOT NULL, normalized_term LONGVARCHAR NOT NULL);
"""


class Builder:
    def __init__(self, path: Path) -> None:
        if path.exists():
            path.unlink()
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        self.url_ids: dict[str, int] = {}
        self.visit_count = 0
        self.dl_count = 0

    @staticmethod
    def chrome_time(unix: float) -> int:
        return int((unix + EPOCH) * 1_000_000)

    def visit(self, url: str, title: str, when: float, *, frm: int = 0, transition: int = LINK) -> int:
        t = self.chrome_time(when)
        if url not in self.url_ids:
            cur = self.db.execute("INSERT INTO urls(url,title,last_visit_time) VALUES (?,?,?)", (url, title, t))
            self.url_ids[url] = cur.lastrowid
        uid = self.url_ids[url]
        self.db.execute("UPDATE urls SET last_visit_time=MAX(last_visit_time,?), visit_count=visit_count+1 WHERE id=?", (t, uid))
        self.visit_count += 1
        self.db.execute("INSERT INTO visits(id,url,visit_time,from_visit,transition) VALUES (?,?,?,?,?)",
                        (self.visit_count, uid, t, frm, transition))
        return self.visit_count

    def search(self, term: str, when: float, *, frm: int = 0) -> int:
        """An omnibox search: a results-page visit + a keyword_search_terms row (like real Chrome)."""
        from urllib.parse import quote_plus
        url = f"https://www.google.com/search?q={quote_plus(term)}"
        v = self.visit(url, f"{term} - Google Search", when, frm=frm, transition=GENERATED)
        self.db.execute("INSERT INTO keyword_search_terms VALUES (?,?,?,?)", (2, self.url_ids[url], term, term.lower()))
        return v

    def download(self, name: str, mime: str, when: float, *, tab_url: str, file_url: str) -> None:
        self.dl_count += 1
        t = self.chrome_time(when)
        path = f"/home/demo/Downloads/{name}"
        self.db.execute(
            "INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.dl_count, f"guid-{self.dl_count}", path, path, t, t + 3_000_000, 1000, 1000, 1,
             tab_url, tab_url, "", mime))
        self.db.execute("INSERT INTO downloads_url_chains VALUES (?,?,?)", (self.dl_count, 0, file_url))

    def finish(self) -> None:
        self.db.commit()
        self.db.close()


def scenario(b: Builder, now: float) -> None:
    day = 86_400
    # --- 3 days ago: researching embedded graph DBs -> downloads a release archive -----------
    t = now - 3 * day
    v1 = b.search("embedded graph database for agents", t)
    v2 = b.visit("https://neo4j.com/blog/agentic-ai/meet-relate/", "Meet Relate by Neo4j: An Embedded Database for AI Agents", t + 40, frm=v1)
    v3 = b.visit("https://relatedb.ai/", "Relate - embedded graph database", t + 130, frm=v2)
    v4 = b.visit("https://relatedb.ai/docs/python", "Relate for Python - docs", t + 260, frm=v3)
    v5 = b.visit("https://github.com/relatedb/relate/releases", "Releases · relatedb/relate", t + 410, frm=v4)
    b.visit("https://ads.example-cdn.com/frame", "ad frame", t + 411, frm=v5, transition=SUBFRAME)   # must be ignored
    b.download("relate-cli-linux-x86_64.tar.gz", "application/gzip", t + 470,
               tab_url="https://github.com/relatedb/relate/releases",
               file_url="https://github.com/relatedb/relate/releases/download/v1.5.0/relate-cli-linux-x86_64.tar.gz")
    # a later look at the same docs, continuing the session
    b.visit("https://relatedb.ai/docs/cypher", "Cypher support - Relate docs", t + 600, frm=v4)

    # --- 40 days ago: an OLD session using the same links (must NOT be stitched to the recent one)
    o = now - 40 * day
    a = b.visit("https://relatedb.ai/", "Relate - embedded graph database", o, transition=TYPED)
    b.visit("https://relatedb.ai/docs/python", "Relate for Python - docs", o + 30, frm=a)

    # --- 9 days ago: invoice from a billing portal ------------------------------------------
    t = now - 9 * day
    m = b.visit("https://mail.example.com/inbox", "Inbox (3) - mail", t, transition=TYPED)
    p = b.visit("https://billing.acme.io/login?next=invoices", "Acme Billing - Sign in", t + 20, frm=m)
    i = b.visit("https://billing.acme.io/invoices", "Invoices - Acme Billing", t + 70, frm=p)
    b.visit("https://billing.acme.io/invoices/8841", "Invoice #8841 - Acme Billing", t + 95, frm=i)
    b.download("invoice-8841.pdf", "application/pdf", t + 110,
               tab_url="https://billing.acme.io/invoices/8841",
               file_url="https://billing.acme.io/invoices/8841/download.pdf")

    # --- 6 days ago: reading papers ------------------------------------------------------------
    t = now - 6 * day
    s = b.search("hnsw index paper", t)
    ab = b.visit("https://arxiv.org/abs/2603.00123", "[2603.00123] Hierarchical graphs for vector search", t + 25, frm=s)
    pdf = b.visit("https://arxiv.org/pdf/2603.00123", "2603.00123.pdf", t + 80, frm=ab)
    b.download("2603.00123.pdf", "application/pdf", t + 85,
               tab_url="https://arxiv.org/pdf/2603.00123", file_url="https://arxiv.org/pdf/2603.00123")
    hn = b.visit("https://news.ycombinator.com/item?id=424242", "Show HN: vector search in 200 lines", t + 400, frm=pdf)
    b.visit("https://github.com/example/tiny-hnsw", "example/tiny-hnsw", t + 470, frm=hn)

    # --- 5 days ago: Hacker News -> engineering blog -> GitHub release (blog is the bridge) -----
    t = now - 5 * day
    h = b.visit("https://news.ycombinator.com/", "Hacker News", t, transition=TYPED)
    hi = b.visit("https://news.ycombinator.com/item?id=431337", "Local-first knowledge graphs | Hacker News", t + 30, frm=h)
    bl = b.visit("https://blog.inkpath.dev/local-first-graphs", "Why we moved our notes app to an embedded graph", t + 90, frm=hi)
    gh = b.visit("https://github.com/inkpath/inkpath", "inkpath/inkpath: local-first notes on a graph", t + 300, frm=bl)
    rel = b.visit("https://github.com/inkpath/inkpath/releases/tag/v0.9.0", "Release v0.9.0 · inkpath/inkpath", t + 360, frm=gh)
    b.download("Inkpath-0.9.0-arm64.dmg", "application/x-apple-diskimage", t + 380,
               tab_url="https://github.com/inkpath/inkpath/releases/tag/v0.9.0",
               file_url="https://github.com/inkpath/inkpath/releases/download/v0.9.0/Inkpath-0.9.0-arm64.dmg")
    b.visit("https://neo4j.com/blog/agentic-ai/meet-relate/", "Meet Relate by Neo4j: An Embedded Database for AI Agents", t + 900, frm=bl)

    # --- 4 days ago: Reddit -> Kaggle dataset (Reddit is the gateway) ---------------------------
    t = now - 4 * day
    r = b.visit("https://www.reddit.com/r/datasets/comments/1x2y3z/air_quality_bogota/",
                "Air quality data for Bogotá, hourly 2020-2026 : r/datasets", t, transition=TYPED)
    kg = b.visit("https://www.kaggle.com/datasets/openaq/bogota-air-quality", "Bogotá Air Quality (OpenAQ) | Kaggle", t + 45, frm=r)
    b.download("bogota-air-quality.csv", "text/csv", t + 120,
               tab_url="https://www.kaggle.com/datasets/openaq/bogota-air-quality",
               file_url="https://storage.googleapis.com/kaggle-data/bogota-air-quality.csv")
    b.visit("https://docs.openaq.org/about/about", "About OpenAQ - docs", t + 400, frm=kg)

    # --- 2 days ago: debugging "database is locked" (StackOverflow bridges Google -> docs) ------
    t = now - 2 * day
    q = b.search("sqlite database is locked python", t)
    so = b.visit("https://stackoverflow.com/questions/2740806/python-sqlite-database-is-locked",
                 "Python SQLite: database is locked - Stack Overflow", t + 20, frm=q)
    py = b.visit("https://docs.python.org/3/library/sqlite3.html", "sqlite3 — DB-API 2.0 interface for SQLite databases", t + 140, frm=so)
    b.visit("https://pypi.org/project/aiosqlite/", "aiosqlite · PyPI", t + 260, frm=so)
    pf = b.visit("https://pypi.org/project/aiosqlite/#files", "aiosqlite · PyPI - Download files", t + 300,
                 frm=b.visit_count)
    b.download("aiosqlite-0.21.0-py3-none-any.whl", "application/octet-stream", t + 310,
               tab_url="https://pypi.org/project/aiosqlite/#files",
               file_url="https://files.pythonhosted.org/packages/aiosqlite-0.21.0-py3-none-any.whl")
    b.visit("https://www.sqlite.org/wal.html", "Write-Ahead Logging", t + 500, frm=py)

    # --- yesterday afternoon: reading about Relate's Cypher (for "what was I doing yesterday?") --
    t = now - day
    c = b.search("relate cypher shortestpath", t)
    cd = b.visit("https://relatedb.ai/docs/cypher", "Cypher support - Relate docs", t + 25, frm=c)
    iss = b.visit("https://github.com/relatedb/relate/issues/212", "shortestPath with relationship filters · Issue #212", t + 240, frm=cd)
    b.visit("https://stackoverflow.com/questions/77001234/cypher-shortestpath-filter", "Cypher shortestPath with a filter - Stack Overflow", t + 420, frm=iss)

    # --- 2.6 days ago: the SQLite lock pushes the search for an embedded graph -> hackathon ----
    # (links the SQLite / Relate / Devpost tabs into ONE thread that only a path query can see)
    t = now - 2.6 * day
    so2 = b.visit("https://stackoverflow.com/questions/2740806/python-sqlite-database-is-locked",
                  "Python SQLite: database is locked - Stack Overflow", t, transition=TYPED)
    alt = b.search("sqlite alternative embedded graph database", t + 30, frm=so2)
    mr = b.visit("https://neo4j.com/blog/agentic-ai/meet-relate/", "Meet Relate by Neo4j: An Embedded Database for AI Agents", t + 70, frm=alt)
    hk = b.visit("https://relate-hackathon.devpost.com/", "Relate Hackathon: Context, Connected - Devpost", t + 200, frm=mr)
    b.visit("https://devpost.com/software/browsergraph/submit", "Submit your project – Relate Hackathon | Devpost", t + 420, frm=hk)
    rc = b.visit("https://relatedb.ai/docs/cypher", "Cypher support - Relate docs", t + 600, frm=hk)
    # --- 4 days ago: a separate thread, the Neo4j certification -----------------------------------
    t = now - 4 * day - 3_600
    ce = b.search("neo4j certification", t)
    ga = b.visit("https://graphacademy.neo4j.com/courses/neo4j-certification/", "Neo4j Certified Professional | GraphAcademy", t + 30, frm=ce)
    m3 = b.visit("https://graphacademy.neo4j.com/courses/neo4j-certification/module-3",
                 "Neo4j Certified Professional – Módulo 3 | GraphAcademy", t + 400, frm=ga)
    b.visit("https://www.youtube.com/watch?v=gr4ph-db", "Graph databases in 10 minutes - YouTube", t + 900, frm=m3)

    # --- a topic picked up over several days, then left: types of machine learning ----------------
    t = now - 12 * day + 9 * 3600
    q1 = b.search("types of machine learning", t)
    m1 = b.visit("https://www.ibm.com/think/topics/machine-learning-types", "Machine learning types | IBM", t + 25, frm=q1)
    m2 = b.visit("https://developers.google.com/machine-learning/intro-to-ml/what-is-ml", "What is machine learning? | Google for Developers", t + 400, frm=m1)
    t = now - 8 * day + 20 * 3600
    q2 = b.search("supervised vs unsupervised machine learning", t)
    m3 = b.visit("https://scikit-learn.org/stable/supervised_learning.html", "1. Supervised learning — scikit-learn", t + 30, frm=q2)
    b.visit("https://scikit-learn.org/stable/modules/clustering.html", "2.3. Clustering — scikit-learn", t + 500, frm=m3)
    t = now - 5 * day + 19 * 3600
    q3 = b.search("reinforcement learning machine learning explained", t)
    m4 = b.visit("https://en.wikipedia.org/wiki/Reinforcement_learning", "Reinforcement learning - Wikipedia", t + 20, frm=q3)
    m5 = b.visit("https://spinningup.openai.com/en/latest/spinningup/rl_intro.html", "Part 1: Key Concepts in RL — Spinning Up", t + 300, frm=m4)
    b.visit("https://spinningup.openai.com/en/latest/spinningup/rl_intro2.html", "Part 2: Kinds of RL Algorithms — Spinning Up", t + 900, frm=m5)

    # --- English lessons, three evenings, the last one a week ago ---------------------------------
    t = now - 14 * day + 21 * 3600
    e1 = b.search("english lessons", t)
    e2 = b.visit("https://www.bbc.co.uk/learningenglish/english/features/6-minute-english", "6 Minute English - BBC Learning English", t + 30, frm=e1)
    b.visit("https://www.bbc.co.uk/learningenglish/english/course/lower-intermediate", "Lower intermediate - BBC Learning English", t + 600, frm=e2)
    t = now - 10 * day + 21 * 3600
    e3 = b.search("english grammar past perfect exercises", t)
    e4 = b.visit("https://www.perfect-english-grammar.com/past-perfect-exercise-1.html", "Past perfect exercise 1 - Perfect English Grammar", t + 20, frm=e3)
    b.visit("https://www.perfect-english-grammar.com/past-perfect-exercise-2.html", "Past perfect exercise 2 - Perfect English Grammar", t + 700, frm=e4)
    t = now - 7 * day + 21 * 3600
    e5 = b.search("english phrasal verbs list", t)
    e6 = b.visit("https://www.englishclub.com/ref/Phrasal_Verbs/", "Phrasal verbs list - EnglishClub", t + 25, frm=e5)
    e7 = b.visit("https://www.englishclub.com/ref/Phrasal_Verbs/T/", "Phrasal verbs starting with T - EnglishClub", t + 500, frm=e6)
    b.visit("https://www.bbc.co.uk/learningenglish/english/course/lower-intermediate/unit-12", "Unit 12 - BBC Learning English", t + 1200, frm=e7)

    # --- chrome:// and file:// pages must be ignored ----------------------------------------------
    b.visit("chrome://settings/", "Settings", now - 100, transition=TYPED)


def noise(b: Builder, now: float, n: int, rng: random.Random) -> None:
    domains = [f"site{i}.example.net" for i in range(400)] + ["github.com", "wikipedia.org", "youtube.com", "reddit.com"]
    t = now - 60 * 86_400
    chain_from = 0
    for k in range(n):
        t += rng.uniform(5, 400)
        if rng.random() < 0.12 or chain_from == 0:     # start a new "session"
            chain_from = 0
            t += rng.uniform(600, 7200)
        dom = rng.choice(domains)
        url = f"https://{dom}/p/{rng.randrange(2000)}"
        chain_from = b.visit(url, f"{dom} page {k % 2000}", t, frm=chain_from, transition=LINK if chain_from else TYPED)
        if rng.random() < 0.002:
            b.download(f"file-{k}.zip", "application/zip", t + 5, tab_url=url, file_url=url + "/dl")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(Path(__file__).with_name("demo_History")))
    ap.add_argument("--noise", type=int, default=0, help="extra random visits (performance testing)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    b = Builder(Path(args.out))
    now = time.time()
    if args.noise:
        noise(b, now - 12 * 86_400, args.noise, random.Random(args.seed))
    scenario(b, now)
    b.finish()
    print(f"Wrote {args.out}  ({b.visit_count} visits, {b.dl_count} downloads)")


if __name__ == "__main__":
    main()
