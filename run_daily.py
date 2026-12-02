#!/usr/bin/env python3
"""Daily orchestrator: daily-discovery, then new-job-packet for the top N shortlisted jobs,
highest pay first. In manual mode, run it during your coding-assistant session: AI steps
become tasks in out/tasks/, and re-running continues where it stopped.

    python run_daily.py [--top 3] [--fit-top N] [--no-web] [--no-alerts] [--no-packets]

Run it while you're at the computer. Nothing is ever submitted or sent.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import sys
import traceback

from agents import core, discover, fit, packet, tracker

CRASHED: list[str] = []


def run_stage(name, action):
    """Keep already stored work usable when a stage fails. Expected provider/source errors
    pause the stage; an unexpected crash is logged, the run continues and exits non-zero."""
    try:
        return action()
    except core.JobbotError as e:
        core.log_decision('run_daily', None, f'{name}_error', str(e))
        core.warn(f'{name} paused: {e}')
        return []
    except Exception as e:  # unattended runs must finish the other stages
        CRASHED.append(name)
        core.log_decision('run_daily', None, f'{name}_crash', type(e).__name__)
        traceback.print_exc(file=sys.stderr)
        core.warn(f'{name} crashed ({type(e).__name__}); other stages continue')
        return []


@contextlib.contextmanager
def single_run():
    """One daily run at a time (a timer and a manual run must not interleave writes)."""
    core.ensure_private()
    with open(core.DATA / ".run_daily.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.JobbotError("another run_daily.py is already running; try again when it finishes")
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def main(argv=None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--top", type=int, default=3, help="packets to build per run")
    p.add_argument("--no-web", action="store_true")
    p.add_argument("--no-alerts", action="store_true")
    p.add_argument("--no-packets", action="store_true")
    p.add_argument("--fit-top", type=int, help="score only the N best pre-screened jobs per run")
    a = p.parse_args(argv)
    CRASHED.clear()
    try:
        with single_run():
            _run(a)
    except core.JobbotError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    if CRASHED:
        sys.exit(2)


def _run(a) -> None:
    print(f"=== jobbot daily run {core.now()} ===")
    new_ids = run_stage('discovery', lambda: discover.run(web=not a.no_web, alerts=not a.no_alerts))
    print(f"discovered {len(new_ids)} new job(s)")
    scored = run_stage('fit', lambda: fit.run() if a.fit_top is None else fit.run(top=a.fit_top))
    print(f"scored {len(scored)} job(s)")
    if getattr(fit, "last_errors", 0) and not scored:
        CRASHED.append("fit")   # every fit call failed (provider down, missing key): not a healthy run
        core.warn(f"all {fit.last_errors} fit call(s) failed")

    packets = []
    if not a.no_packets and a.top > 0:
        conn = core.connect()
        top = conn.execute(
            "SELECT j.id FROM jobs j JOIN fit f ON f.job_id=j.id "
            "WHERE j.status IN ('shortlisted','packet_drafted','reviewed') AND j.active=1 "
            f"ORDER BY {core.PAY_ORDER_SQL}, f.score DESC LIMIT ?", (a.top,)).fetchall()
        for row in top:
            try:
                r = packet.build(row["id"])
            except core.ManualTaskPending as e:
                r = {"job_id": row["id"], "status": "waiting_for_claude", "reason": str(e)}
            except Exception as e:  # one bad packet must not stop the run
                core.log_decision("run_daily", row["id"], "packet_error", repr(e))
                r = {"job_id": row["id"], "status": "error", "reason": repr(e)}
            print(f"packet {r['job_id']}: {r['status']}")
            packets.append(r)

    print(tracker.daily_log(new_ids, packets))
    if (core.DATA / "connectors.yaml").exists():
        from agents import obsidian
        notes = run_stage('obsidian', lambda: obsidian.sync() if obsidian.config_present() else {})
        if notes:
            print(f"obsidian: {notes['written']} note(s) updated in {notes['folder']}")
            for m in notes.get("reminders", []):
                print(f"obsidian: you ticked applied for {m['job_id']}; record it with "
                      f"python jobbot.py mark-applied {m['job_id']}")
    pending = core.pending_tasks()
    if pending:
        print(f"{len(pending)} AI step(s) waiting for your coding assistant in {core.tasks_dir()}; "
              "answer them with your coding assistant, then re-run run_daily.py")


if __name__ == "__main__":
    main()
