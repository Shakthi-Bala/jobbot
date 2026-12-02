import fcntl

import pytest

from agents import core


def _quiet(monkeypatch, run_daily):
    monkeypatch.setattr(run_daily.discover, "run", lambda **kw: [])
    monkeypatch.setattr(run_daily.tracker, "daily_log", lambda *a: "done")


def test_unexpected_crash_continues_then_exits_nonzero(env, monkeypatch):
    import run_daily
    _quiet(monkeypatch, run_daily)
    monkeypatch.setattr(run_daily.discover, "run", lambda **kw: {}["boom"])
    calls = []
    monkeypatch.setattr(run_daily.fit, "run", lambda: calls.append("fit") or run_daily.fit.FitBatch())
    with pytest.raises(SystemExit) as e:
        run_daily.main(["--no-packets"])
    assert e.value.code == 2 and calls == ["fit"]
    assert "discovery_crash" in core.DECISIONS_PATH.read_text()


def test_second_concurrent_run_is_refused(env, monkeypatch, capsys):
    import run_daily
    _quiet(monkeypatch, run_daily)
    monkeypatch.setattr(run_daily.fit, "run", run_daily.fit.FitBatch)
    with open(core.DATA / ".run_daily.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(SystemExit) as e:
            run_daily.main(["--no-packets"])
    assert e.value.code == 1 and "already running" in capsys.readouterr().err
    run_daily.main(["--no-packets"])                       # lock released: runs normally


def test_fit_backlog_survives_a_malformed_job(env, monkeypatch):
    from agents import discover, fit
    conn = core.connect()
    ids = discover.upsert_jobs(conn, [{"company": "A", "title": t, "location": "", "source": "manual",
                                       "raw_text": "x", "raw_html": ""} for t in ("One", "Two")],
                               targets={}, parse=False)

    def score(c, jid, p):
        if jid == ids[0]:
            raise KeyError("parsed")
        return {"job_id": jid, "decision": "shortlist"}
    monkeypatch.setattr(fit, "score_job", score)
    batch = fit.run()
    assert [r["job_id"] for r in batch.results] == [ids[1]]
    assert (batch.scored, batch.failed, batch.exit_code) == (1, 1, 1)
