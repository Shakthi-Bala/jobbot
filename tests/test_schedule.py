import pytest

from agents import core, schedule


def test_units_run_daily_with_private_home(env):
    u = schedule.units("07:30", python="/opt/py/bin/python")
    service, timer = u["jobbot-daily.service"], u["jobbot-daily.timer"]
    assert "OnCalendar=*-*-* 07:30:00" in timer and "Persistent=true" in timer
    assert f"ExecStart=/opt/py/bin/python {core.ROOT / 'run_daily.py'} --no-packets --fit-top 20" in service
    assert f"EnvironmentFile=-{core.PRIVATE / '.env'}" in service
    assert f"JOBBOT_HOME={core.PRIVATE}" in service and "UnsetEnvironment=PYTHONPATH" in service


@pytest.mark.parametrize("args", ["--rm -rf", "--top x", "--top", "; echo hi", "--fit-top 5 --oops"])
def test_rejects_unknown_or_malformed_args(args):
    with pytest.raises(core.JobbotError):
        schedule.parse_args(args)


@pytest.mark.parametrize("time", ["8:00", "24:00", "08:60", "now"])
def test_rejects_bad_time(time):
    with pytest.raises(core.JobbotError):
        schedule.units(time)


def test_install_and_remove(env, tmp_path, monkeypatch):
    monkeypatch.setenv("JOBBOT_MODE", "manual")
    calls = []
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setattr(schedule, "_systemctl", lambda *a: calls.append(a))
    written = schedule.install("09:15", "--top 1")
    assert all(p.exists() for p in written) and ("enable", "--now", "jobbot-daily.timer") in calls
    assert "--top 1" in written[0].read_text()
    assert len(schedule.remove()) == 2 and not any(p.exists() for p in written)
    assert schedule.remove() == []


def test_api_mode_needs_key_in_private_env(env, monkeypatch):
    monkeypatch.setenv("JOBBOT_MODE", "api")
    with pytest.raises(core.JobbotError, match="ANTHROPIC_API_KEY"):
        schedule.install()
    (core.PRIVATE / ".env").write_text("ANTHROPIC_API_KEY=sk-test\n")
    assert schedule.api_key_problem() is None


def test_paths_with_spaces_and_apostrophes_verify(env, tmp_path, monkeypatch):
    import shutil, subprocess
    if not shutil.which("systemd-analyze"):
        pytest.skip("no systemd-analyze")
    weird = tmp_path / "my jobs'"
    weird.mkdir()
    monkeypatch.setattr(core, "ROOT", weird)
    (weird / "run_daily.py").write_text("")
    for name, text in schedule.units(python=shutil.which("python3")).items():
        (tmp_path / name).write_text(text)
    r = subprocess.run(["systemd-analyze", "--user", "verify", str(tmp_path / "jobbot-daily.service")],
                       capture_output=True, text=True)
    assert "not absolute" not in r.stderr and "Invalid" not in r.stderr, r.stderr


def test_daily_run_fails_when_every_fit_call_fails(env, monkeypatch):
    import run_daily
    from agents import fit
    monkeypatch.setattr(run_daily.discover, "run", lambda **kw: [])
    monkeypatch.setattr(run_daily.tracker, "daily_log", lambda *a: "done")

    def all_fail():
        fit.last_errors = 3
        return []
    monkeypatch.setattr(run_daily.fit, "run", all_fail)
    with pytest.raises(SystemExit) as e:
        run_daily.main(["--no-packets"])
    assert e.value.code == 2
