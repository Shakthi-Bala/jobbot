#!/usr/bin/env python3
"""Daily orchestrator: daily-discovery, then new-job-packet for the top N shortlisted jobs,
highest pay first. In manual mode, run it during your coding-assistant session: AI steps
become tasks in out/tasks/, and re-running continues where it stopped.

    python run_daily.py [--top 3] [--fit-top N] [--no-web] [--no-alerts] [--no-packets]

Run it while you're at the computer. Nothing is ever submitted or sent.
"""
from __future__ import annotations

import argparse
import sys
import traceback

from agents import core, discover, fit, packet, tracker

CRASHED: list[str] = []
FAILED: list[str] = []


def run_stage(name, action):
    """Keep already stored work usable when a stage fails. Expected provider/source errors
    pause the stage; an unexpected crash is logged, the run continues and exits non-zero."""
    try:
        return action()
    except core.ManualTaskPending:
        return []
    except core.JobbotError as e:
        FAILED.append(name)
        core.log_decision('run_daily', None, f'{name}_error', str(e))
        core.warn(f'{name} paused: {e}')
        return []
    except Exception as e:  # unattended runs must finish the other stages
        CRASHED.append(name)
        core.log_decision('run_daily', None, f'{name}_crash', type(e).__name__)
        traceback.print_exc(file=sys.stderr)
        core.warn(f'{name} crashed ({type(e).__name__}); other stages continue')
        return []


def main(argv=None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--top", type=int, default=3, help="packets to build per run")
    p.add_argument("--no-web", action="store_true")
    p.add_argument("--no-alerts", action="store_true")
    p.add_argument("--no-packets", action="store_true")
    p.add_argument("--fit-top", type=int, help="score only the N best pre-screened jobs per run")
    a = p.parse_args(argv)
    CRASHED.clear()
    FAILED.clear()
    discover.last_errors.clear()
    try:
        with core.workflow_lock():
            pending = _run(a)
    except core.JobbotError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    if CRASHED:
        sys.exit(2)
    if FAILED:
        sys.exit(1)
    if pending:
        sys.exit(3)


def _run(a) -> bool:
    print(f"=== jobbot daily run {core.now()} ===")
    new_ids = run_stage('discovery', lambda: discover.run(web=not a.no_web, alerts=not a.no_alerts))
    if discover.last_errors:
        FAILED.extend(discover.last_errors)
        core.warn('discovery incomplete: ' + ', '.join(sorted(set(discover.last_errors))))
    print(f"discovered {len(new_ids)} new job(s)")
    if (core.DATA / "outlook.yaml").exists():
        from agents import outlook
        inbox = run_stage('outlook', outlook.scan)
        if inbox:
            for x in inbox["recorded"]:
                print(f"outlook: recorded rejected for {x['job_id']} {x['company']} ({x['subject']})")
            if inbox["review"]:
                print(f"outlook: {len(inbox['review'])} possible rejection(s) to review in {core.OUT / 'inbox_review.md'}")
    batch = run_stage('fit', lambda: fit.run() if a.fit_top is None else fit.run(top=a.fit_top))
    if isinstance(batch, fit.FitBatch):
        print(batch.summary())
        if batch.exit_code == 1:
            FAILED.append('fit')
    else:
        batch = fit.FitBatch()

    packets = []
    if not a.no_packets and a.top > 0:
        conn = core.connect()
        floor = core.min_salary(core.load_profile())
        top = conn.execute(
            "SELECT j.id FROM jobs j JOIN fit f ON f.job_id=j.id "
            "WHERE j.status IN ('shortlisted','packet_drafted','reviewed') AND j.active=1 "
            f"AND NOT {core.MANUAL_SKIP_SQL} AND (? <= 0 OR j.comp_max IS NULL OR j.comp_max >= ?) "
            f"ORDER BY {core.PAY_ORDER_SQL}, f.score DESC LIMIT ?", (floor, floor, a.top)).fetchall()
        conn.close()
        for row in top:
            try:
                r = packet.build(row["id"])
            except core.ManualTaskPending as e:
                r = {"job_id": row["id"], "status": "waiting_for_claude", "reason": str(e)}
            except Exception as e:  # one bad packet must not stop the run
                FAILED.append("packet")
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
                      f"python jobbot.py mark-applied {m['job_id']} --list-resumes")
    pending = core.pending_tasks()
    if pending:
        print(f"{len(pending)} AI step(s) waiting for your coding assistant in {core.tasks_dir()}; "
              "answer them with your coding assistant, then re-run run_daily.py")
    return bool(pending or batch.pending or any(p['status'] == 'waiting_for_claude' for p in packets))


if __name__ == "__main__":
    main()
