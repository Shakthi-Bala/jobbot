"""Scheduled daily runs with a systemd user timer.

    python jobbot.py schedule                 show what would be installed
    python jobbot.py schedule --install [--time 08:00] [--args "--no-packets --fit-top 20"]
    python jobbot.py schedule --remove

The timer runs run_daily.py once a day as you (no root), catching up after the
machine was off (Persistent=true). Nothing is ever submitted or sent; the default
arguments skip packet building and cap model calls to the 20 best pre-screened jobs.
Logs: journalctl --user -u jobbot-daily
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import core

NAME = "jobbot-daily"
DEFAULT_ARGS = "--no-packets --fit-top 20"
ALLOWED_ARGS = {"--top", "--fit-top", "--no-web", "--no-alerts", "--no-packets"}


def unit_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user"


def _safe(arg: str) -> str:
    if re.search(r"[\"\\\n%$]", arg):
        raise core.JobbotError(f"unsupported character in a scheduled path or argument: {arg!r}")
    return arg


def _quote(arg: str) -> str:
    """Double-quoted unless plainly safe, so spaces and apostrophes are literal for systemd."""
    _safe(arg)
    return arg if re.fullmatch(r"[\w./=:+-]+", arg) else f'"{arg}"'


def parse_args(args: str) -> list[str]:
    """Only run_daily.py flags; values must be small integers."""
    parts = shlex.split(args or "")
    i = 0
    while i < len(parts):
        flag = parts[i]
        if flag not in ALLOWED_ARGS:
            raise core.JobbotError(f"{flag!r} is not a run_daily.py option ({', '.join(sorted(ALLOWED_ARGS))})")
        if flag in ("--top", "--fit-top"):
            if i + 1 >= len(parts) or not parts[i + 1].isdigit():
                raise core.JobbotError(f"{flag} needs a number")
            i += 1
        i += 1
    return parts


def units(time: str = "08:00", args: str | None = None, python: str | None = None) -> dict[str, str]:
    args = DEFAULT_ARGS if args is None else args
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        raise core.JobbotError("--time must be HH:MM (24-hour)")
    python = python or sys.executable
    exec_start = " ".join(_quote(a) for a in [python, str(core.ROOT / "run_daily.py"), *parse_args(args)])
    # API keys come from the private .env (KEY=value lines, mode 600); "-" = optional.
    env = (f"Environment={_quote('JOBBOT_HOME=' + str(core.PRIVATE))}\n"
           f"EnvironmentFile=-{_safe(str(core.PRIVATE / '.env'))}\n")
    service = (
        "[Unit]\nDescription=jobbot daily discovery and fit (never applies or sends)\n"
        "After=network-online.target\nWants=network-online.target\n\n"
        "[Service]\nType=oneshot\n"
        f"WorkingDirectory={_safe(str(core.ROOT))}\n{env}"
        "Environment=PYTHONUNBUFFERED=1\nUnsetEnvironment=PYTHONPATH\n"
        "SuccessExitStatus=3\n"  # a manual task is waiting, not a provider failure
        f"ExecStart={exec_start}\nNice=10\nTimeoutStartSec=2h\n")
    timer = (
        "[Unit]\nDescription=Run jobbot daily\n\n"
        f"[Timer]\nOnCalendar=*-*-* {time}:00\nPersistent=true\nRandomizedDelaySec=10min\n\n"
        "[Install]\nWantedBy=timers.target\n")
    return {f"{NAME}.service": service, f"{NAME}.timer": timer}


def _systemctl(*args: str) -> None:
    if not shutil.which("systemctl"):
        raise core.JobbotError("systemctl not found; this needs systemd (use cron instead)")
    r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)
    if r.returncode:
        raise core.JobbotError(f"systemctl --user {' '.join(args)}: {r.stderr.strip()[:300]}")


def api_key_problem() -> str | None:
    """A timer has none of your shell's variables: in API mode the key must be in .env."""
    try:
        manual = core.is_manual()
    except core.JobbotError as e:
        return str(e)
    env = core.PRIVATE / ".env"
    if manual or (env.exists() and re.search(r"^\s*ANTHROPIC_API_KEY=\S", env.read_text(), re.M)):
        return None
    return (f"API mode, but {env} has no ANTHROPIC_API_KEY=...; scheduled model calls would fail. "
            "Add it there (chmod 600) or set `mode: manual` in models.yaml")


def install(time: str = "08:00", args: str | None = None) -> list[Path]:
    problem = api_key_problem()
    if problem:
        raise core.JobbotError(problem)
    files = units(time, args)
    d = unit_dir()
    d.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in files.items():
        path = d / name
        path.write_text(text)
        written.append(path)
    _systemctl("daemon-reload")
    _systemctl("enable", "--now", f"{NAME}.timer")
    return written


def remove() -> list[Path]:
    d = unit_dir()
    if (d / f"{NAME}.timer").exists():
        try:
            _systemctl("disable", "--now", f"{NAME}.timer")
        except core.JobbotError as e:
            core.warn(str(e))
    removed = []
    for name in (f"{NAME}.service", f"{NAME}.timer"):
        if (d / name).exists():
            (d / name).unlink()
            removed.append(d / name)
    if removed:
        try:
            _systemctl("daemon-reload")
        except core.JobbotError as e:
            core.warn(str(e))
    return removed
