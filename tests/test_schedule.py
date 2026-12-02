import pytest

from agents import core, schedule


def test_units_run_daily_with_private_home(env):
    u = schedule.units("07:30", python="/opt/py/bin/python")
    service, timer = u["jobbot-daily.service"], u["jobbot-daily.timer"]
    assert "OnCalendar=*-*-* 07:30:00" in timer and "Persistent=true" in timer
    assert f"ExecStart=/opt/py/bin/python {core.ROOT / 'run_daily.py'} --no-packets --fit-top 20" in service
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
    calls = []
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setattr(schedule, "_systemctl", lambda *a: calls.append(a))
    written = schedule.install("09:15", "--top 1")
    assert all(p.exists() for p in written) and ("enable", "--now", "jobbot-daily.timer") in calls
    assert "--top 1" in written[0].read_text()
    assert len(schedule.remove()) == 2 and not any(p.exists() for p in written)
    assert schedule.remove() == []
