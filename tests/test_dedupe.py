import itertools

from agents import core, dedupe, discover, simplify

_ids = itertools.count()


def _add(conn, **kw):
    job = {"company": "Acme Robotics", "title": "Perception Engineer", "location": "Boston, MA",
           "url": None, "req_id": None, "source": "manual", "raw_text": "Build SLAM.", "raw_html": ""} | kw
    jid = f"job{next(_ids):08d}"
    conn.execute("INSERT INTO jobs (id, company, title, location, req_id, url, source, first_seen, active, "
                 "raw_text, raw_html, status, comp_max) VALUES (?,?,?,?,?,?,?,?,1,?,?,'discovered',?)",
                 (jid, job["company"], job["title"], job["location"], job["req_id"], job["url"], job["source"],
                  kw.get("first_seen", core.now()), job["raw_text"], "", kw.get("comp_max")))
    conn.commit()
    return jid


def test_same_posting_across_sources_and_spellings_is_one_job(env):
    conn = core.connect()
    board = _add(conn, company="Acme", url="https://careers.acme.com/jobs?gh_jid=7309064", source="greenhouse",
                 first_seen="2026-01-01T00:00:00+00:00", comp_max=150000)
    simp = _add(conn, company="Acme, Inc.", url="https://boards.greenhouse.io/acme/jobs/7309064",
                source="simplify")
    conn.execute("INSERT INTO fit (job_id, score, decision) VALUES (?, 80, 'shortlist')", (board,))
    conn.execute("UPDATE jobs SET status='shortlisted' WHERE id=?", (board,))
    conn.commit()
    r = dedupe.run(conn)
    assert len(r["merged"]) == 1 and r["merged"][0]["strength"] == "strong"
    kept = r["merged"][0]["kept"]
    assert kept == simp                                         # the fetchable ATS link wins
    row = core.get_job(conn, kept)
    assert row["status"] == "shortlisted" and row["first_seen"].startswith("2026-01-01")
    assert conn.execute("SELECT job_id FROM fit").fetchone()[0] == kept and row["comp_max"] == 150000
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    assert dedupe.run(conn) == {"merged": [], "skipped": []}                            # idempotent


def test_different_postings_or_requisitions_stay_separate(env):
    conn = core.connect()
    _add(conn, url="https://careers.acme.com/jobs?gh_jid=1", req_id="SHARED")
    _add(conn, url="https://careers.acme.com/jobs?gh_jid=2", req_id="SHARED")      # Greenhouse location variant
    _add(conn, req_id="R-1", location="Seattle, WA")
    _add(conn, req_id="R-2", location="Seattle, WA")
    _add(conn, title="Perception Engineer", location="Austin, TX")
    _add(conn, title="Planning Engineer", location="Boston, MA")
    assert dedupe.find_groups(conn) == []


def test_no_chaining_through_a_vague_row(env):
    conn = core.connect()
    _add(conn, req_id="R-1", location="Boston, MA")
    _add(conn, location="")                                   # compatible with either
    _add(conn, req_id="R-2", location="Boston, MA")
    groups = dedupe.find_groups(conn)
    assert len(groups) == 1 and len(groups[0]["rows"]) == 2 and groups[0]["strength"] == "likely"
    assert dedupe.find_groups(conn, strong_only=True) == []


def test_two_rows_with_history_are_left_for_you(env):
    conn = core.connect()
    a = _add(conn, location="Boston, MA")
    b = _add(conn, location="Boston, Massachusetts", source="alert_email")
    for jid in (a, b):
        core.record_action(conn, jid, "me", "applied")
    r = dedupe.run(conn, likely=True)
    assert r["merged"] == [] and len(r["skipped"]) == 1
    core.connect().execute("DELETE FROM actions WHERE job_id=?", (a,)).connection.commit()
    assert "--likely" in dedupe.run(conn)["skipped"][0]["reason"]      # likely: never merged unasked
    r = dedupe.run(conn, likely=True)
    assert r["merged"][0]["kept"] == b                         # the row with your history is kept
    assert conn.execute("SELECT COUNT(*) FROM actions WHERE job_id=? AND action='applied'", (b,)).fetchone()[0] == 1


def test_posting_id_reuses_row_for_career_site_link(env):
    conn = core.connect()
    board = _add(conn, company="Acme", url="https://careers.acme.com/jobs?gh_jid=55", source="greenhouse")
    job = {"company": "Acme Inc", "title": "Perception Engineer", "location": "Boston, MA",
           "url": "https://boards.greenhouse.io/acme/jobs/55", "req_id": "55"}
    assert discover.posting_id(conn, job) == board
    assert simplify._key(job["url"]) == simplify._key("https://careers.acme.com/jobs?gh_jid=55")


def test_discover_run_merges_strong_duplicates(env, monkeypatch):
    conn = core.connect()
    a = _add(conn, url="https://careers.acme.com/jobs?gh_jid=9", first_seen="2026-01-01T00:00:00+00:00")
    b = _add(conn, url="https://boards.greenhouse.io/acme/jobs/9", source="simplify")
    monkeypatch.setattr(discover, "poll_boards", lambda *a: [b])
    ids = discover.run(web=False, alerts=False, simplify=False)
    assert ids == [] and conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_similar_cities_and_distinct_pages_stay_separate(env):
    conn = core.connect()
    _add(conn, title="Software Engineer", location="San Jose, CA")
    _add(conn, title="Software Engineer", location="San Diego, CA")
    _add(conn, title="Robotics Engineer", location="Remote US")
    _add(conn, title="Robotics Engineer", location="Remote Canada")
    _add(conn, title="Planning Engineer", url="https://acme.wd5.myworkdayjobs.com/Ext/job/Boston/P_R1")
    _add(conn, title="Planning Engineer", url="https://acme.wd5.myworkdayjobs.com/Ext/job/Boston/P_R2")
    assert dedupe.find_groups(conn) == []
