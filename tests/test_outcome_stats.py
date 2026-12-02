from agents import core, discover, tracker


def _job(conn, title, source, comp_max, family=None):
    [jid] = discover.upsert_jobs(conn, [{"company": "A", "title": title, "location": "", "source": source,
                                         "raw_text": "SLAM, VIO and camera calibration.", "raw_html": "",
                                         "comp_max": comp_max}], targets={}, parse=False)
    if family:
        conn.execute("UPDATE jobs SET resume_family=? WHERE id=?", (family, jid))
        conn.commit()
    return jid


def _act(conn, jid, action, at):
    conn.execute("INSERT INTO actions (job_id, actor, action, at) VALUES (?, 'me', ?, ?)", (jid, action, at))
    conn.commit()


def test_rates_by_source_pay_and_version(env):
    conn = core.connect()
    a = _job(conn, "Perception Engineer", "greenhouse", 210_000, "perception")
    b = _job(conn, "Robotics Software Engineer", "simplify", 130_000, "robotics_swe")
    c = _job(conn, "Perception Engineer II", "simplify", None)                 # version derived on the fly
    _job(conn, "Not Applied", "lever", 300_000)
    for jid in (a, b, c):
        _act(conn, jid, "applied", "2026-11-01T00:00:00+00:00")
    _act(conn, a, "interview", "2026-11-05T00:00:00+00:00")
    _act(conn, b, "rejected", "2026-11-11T00:00:00+00:00")
    apps = {x["id"]: x for x in tracker.applications(conn)}
    assert set(apps) == {a, b, c} and apps[c]["version"] == "perception"
    assert apps[a]["days_to_reply"] == 4 and apps[b]["replied"] and not apps[b]["interview"]
    text = "\n".join(tracker.outcome_stats(conn, core.load_profile()))
    assert "3 applied, 2 replied (67%), 1 reached interview" in text and "median 10 day(s)" in text
    assert "| simplify* | 2 | 1 | 0 | 50% | 0% |" in text
    assert "| $200K+* | 1 | 1 | 1 | 100% | 100% |" in text
    assert text.index("$200K+") < text.index("$120-150K") < text.index("pay not listed")
    assert "| perception* | 2 | 1 | 1 | 50% | 50% |" in text
    weekly = tracker.weekly_review()
    assert "### By résumé version" in weekly and "## Threshold tuning" in weekly


def test_no_applications(env):
    assert "No applications recorded yet" in "\n".join(tracker.outcome_stats(core.connect(), {}))


def test_backdated_application_with_timestamped_reply(env):
    conn = core.connect()
    jid = _job(conn, "Perception Engineer", "manual", None)
    _act(conn, jid, "applied", "2026-11-01")                     # date from the spreadsheet
    _act(conn, jid, "responded", "2026-11-04T09:00:00+00:00")
    assert tracker.applications(conn)[0]["days_to_reply"] == 3
