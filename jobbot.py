#!/usr/bin/env python3
"""jobbot command line. Every command stops before anything irreversible.

    python jobbot.py init                      create the tracker DB, copy example data
    python jobbot.py doctor                    check packages, renderers, profile, hooks, folders, deadlines
    python jobbot.py discover [--no-web] [--no-alerts] [--no-simplify]
    python jobbot.py simplify [--dry-run]      new-grad/internship postings from the SimplifyJobs lists
    python jobbot.py boards [--top N] [--all]  ATS boards on the Simplify lists missing from companies.yaml
    python jobbot.py boards --from FILE        ATS boards linked in a saved page (e.g. a job aggregator)
    python jobbot.py browse                    job-site searches for your assistant to read in its browser
    python jobbot.py prescreen [--top N]        rank the unscored backlog by titles/keywords (no AI)
    python jobbot.py fit [JOB_ID ...] [--top N]  --top: only the N best pre-screened jobs
    python jobbot.py add-jd FILE --company C --title T [--location L --url U --req-id R]
    python jobbot.py packet JOB_ID [--skip-review] [--offline] [--force]
    python jobbot.py approve JOB_ID            keep this packet's bullet wording for later jobs
    python jobbot.py checks JOB_ID [--offline] [--outreach]
    python jobbot.py outreach JOB_ID
    python jobbot.py mark-applied JOB_ID --list-resumes | --resume-version N | --resume-file PDF | --no-resume
    python jobbot.py unskip JOB_ID             return a manually skipped job to the backlog
    python jobbot.py mark-sent CONTACT_ID      you sent the message; schedules a follow-up
    python jobbot.py outcome JOB_ID {responded,interview,rejected,offer,closed} [--note N]
    python jobbot.py prep JOB_ID [--force]     interview prep packet once you record an interview
    python jobbot.py followups [--draft]
    python jobbot.py jobs [--status S]
    python jobbot.py weekly
    python jobbot.py eval run LABEL | eval compare LABEL_A LABEL_B
    python jobbot.py gaps [JOB_ID ...] [--top N] [--summary]   what you're missing, highest pay first
    python jobbot.py dedupe [--dry-run] [--likely]   merge the same role found by several sources
    python jobbot.py ingest URL [URL ...]       add postings by ATS URL (manual-mode web search)
    python jobbot.py tasks [--check]           manual mode: pending assistant tasks
    python jobbot.py schedule [--install [--time HH:MM] [--args A] | --remove]   daily systemd user timer
    python jobbot.py mcp | mcp-config          MCP server for Claude Desktop / Claude Code
    python jobbot.py obsidian [--dry-run]      one Obsidian note per job + a dashboard note
    python jobbot.py master [--draft] [--family F | --for JOB_ID]   master resume; F = perception|rl|robotics_swe|ml
    python jobbot.py version JOB_ID [F|auto] | version --all   resume version per job (auto, or your override)
    python jobbot.py sheet                     refresh data/applications.xlsx (keeps your Applied?/Notes)
    python jobbot.py privacy [--install-hook]  refuse to commit/push if tracked files contain your personal details
    python jobbot.py migrate-private [--dry-run]   move personal files out of this checkout
    python jobbot.py backup [--to DIR] [--recipient KEY | --passphrase-file F] [--verify]   encrypted backup

Personal files live outside the checkout in ~/jobbot-data (override with JOBBOT_HOME);
data/... and out/... below are inside that folder.

Manual mode (models.yaml `mode: manual`) uses no API key: each AI step is written to
out/tasks/<key>.task.md, your coding assistant writes <key>.answer.json, and you
re-run the same command to continue.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import shlex
import shutil
import sys
from pathlib import Path

from agents import core


def cmd_init(_):
    from agents import privacy
    left = privacy.layout_problems()
    if left:
        raise core.JobbotError('; '.join(left))
    core.ensure_private()
    core.connect().close()
    models = core.PRIVATE / 'models.yaml'
    if not models.exists():
        shutil.copy(core.ROOT / 'models.example.yaml', models)
    for name, example in (("profile", "profile.example"), ("answers_bank", "answers_bank.example"),
                          ("companies", "companies")):
        src, dst = core.REPO_DATA / f"{example}.yaml", core.DATA / f"{name}.yaml"
        if not dst.exists():
            shutil.copy(src, dst)
            print(f"created {core.display(dst)} from the example; fill it in")
    print(f"private folder: {core.PRIVATE} (outside git; only you can read it)")
    print(f"tracker ready at {core.display(core.DB_PATH)}")


def cmd_doctor(_):
    from agents import doctor
    results = doctor.run()
    for level, area, message in results:
        print(f"{level:<4} {area:<9} {message}")
    fails = sum(r[0] == doctor.FAIL for r in results)
    warns = sum(r[0] == doctor.WARN for r in results)
    print(f"\n{fails} problem(s), {warns} warning(s)" if fails or warns else "\neverything looks good")
    sys.exit(1 if fails else 0)


def cmd_backup(a):
    from agents import backup
    if a.recipient and a.passphrase_file:
        raise core.JobbotError("use --recipient or --passphrase-file, not both")
    path = backup.create(Path(a.to) if a.to else None, a.recipient,
                         Path(a.passphrase_file) if a.passphrase_file else None, keep=a.keep)
    print(f"encrypted backup: {path} ({path.stat().st_size // 1024} KB, mode 600)")
    if a.verify:
        print(f"verified: {backup.verify(path, Path(a.passphrase_file) if a.passphrase_file else None)} "
              "archive entries decrypt cleanly")
    for p in backup.plaintext_copies(path.parent):
        print(f"  unencrypted copy still here: {p.name}  (delete it once you trust the encrypted backup)")


def cmd_migrate_private(a):
    from agents import migrate
    r = migrate.run(dry_run=a.dry_run)
    print(f"{'would move' if a.dry_run else 'moved'} {r['moved']} private file(s) to {r['to']}")


def cmd_demo(_):
    from agents import demo
    demo.run()


def cmd_discover(a):
    from agents import discover
    discover.last_errors.clear()
    ids = discover.run(web=not a.no_web, alerts=not a.no_alerts, simplify=not a.no_simplify)
    print(f"{len(ids)} new job(s), highest pay first")
    _print_jobs(ids)
    from agents import browse
    note = browse.reminder(core.connect())
    if note:
        print("\nNot covered by this run:\n" + "\n".join(f"  {n}" for n in note.splitlines()))
    _pending_note()
    if discover.last_errors:
        raise core.JobbotError("Discovery incomplete: " + ", ".join(sorted(set(discover.last_errors))))


def cmd_simplify(a):
    from agents import simplify
    cfg = simplify.config()
    if not cfg:
        raise core.JobbotError('Add a `simplify:` section with `lists:` to data/companies.yaml (see docs/configuration.md)')
    profile = core.load_profile()
    r = simplify.run(core.connect(), profile.get('targets', {}), core.min_salary(profile), cfg, a.dry_run)
    print(f"{r['matched']} new listing(s) match your targets; {r['manual']} need a pasted description")
    if r.get('closed'):
        print(f"{len(r['closed'])} tracked job(s) {'would be' if a.dry_run else ''} closed: "
              "the listing closed or the posting is gone".replace("  ", " "))
    if a.dry_run:
        if r.get("errors"):
            raise core.JobbotError("Simplify listings incomplete")
        return
    if r['manual_path']:
        print(f"  see {r['manual_path']}")
    print(f"{len(r['new_ids'])} new job(s) added")
    _print_jobs(r['new_ids'])
    _pending_note()
    if r.get("errors"):
        raise core.JobbotError("Simplify listings incomplete")


def cmd_browse(a):
    from agents import browse
    found = browse.pages()
    if not found:
        raise core.JobbotError('Add a `browse:` list of search pages to data/companies.yaml (see docs/configuration.md)')
    for p in found:
        print(f"{p['name']:<16} {p['url']}")
    print("\njobbot does not fetch these sites. Ask your assistant to follow "
          "skills/jobbot-mode/playbooks/job-board-search.md, or open them yourself and use add-jd.")


def _boards_from(a):
    from agents import browse, simplify
    text = sys.stdin.read() if a.from_file == '-' else Path(a.from_file).read_text(errors='replace')
    found = browse.suggest(text, core.load_profile().get('targets', {}))
    shown = [b for b in found if a.all or b['matching'] or b['error']][:a.top]
    for b in shown:
        print(f"{b['name']:<32} {b['ats']:<10} {b['slug']:<24} " + (
            f"board unreadable ({b['error']}); check the slug by hand" if b['error'] else
            f"{b['matching']:>3} matching / {b['open']} open"))
    ok = [b for b in shown if not b['error']]
    if ok:
        print("\nTo poll these boards in full, add to `companies:` in data/companies.yaml "
              "(Lever and Ashby names are the slug; correct them):")
        print("\n".join(simplify.board_yaml(b) for b in ok))
    print(f"\n{len(found)} linked board(s) not in companies.yaml" + ("" if a.all else
          f"; {len(found) - len(shown)} more hidden (--all, --top)"))


def cmd_boards(a):
    if a.from_file:
        return _boards_from(a)
    from agents import simplify
    cfg = simplify.config()
    if not cfg:
        raise core.JobbotError('Add a `simplify:` section with `lists:` to data/companies.yaml (see docs/configuration.md)')
    found = simplify.suggest_boards(core.connect(), core.load_profile().get('targets', {}), cfg)
    shown = [b for b in found if a.all or b['matching'] or b['moved_from']][:a.top]
    for b in shown:
        print(f"{b['name']:<32} {b['ats']:<10} {b['slug']:<24} {b['matching']:>3} matching / "
              f"{b['open']} open on Simplify" + (f", {b['tracked']} already tracked" if b['tracked'] else "")
              + (f"  <- MOVED? companies.yaml polls {b['moved_from']}" if b['moved_from'] else ""))
    if shown:
        print("\nTo poll these boards in full, add to `companies:` in data/companies.yaml:")
        print("\n".join(simplify.board_yaml(b) for b in shown))
    print(f"\n{len(found)} board(s) not in companies.yaml" + ("" if a.all else
          f"; {len(found) - len(shown)} more hidden (--all, --top)"))


def cmd_obsidian(a):
    from agents import obsidian
    r = obsidian.sync(dry_run=a.dry_run)
    verb = "would write" if a.dry_run else "wrote"
    print(f"{r['notes']} job note(s) in {r['folder']}; {verb} {r['written']} ({r['created']} new)")
    for m in r.get("reminders", []):
        print(f"  ticked applied in Obsidian, not recorded: {m['label']}\n"
              f"    python jobbot.py mark-applied {m['job_id']} --list-resumes")


def cmd_schedule(a):
    from agents import schedule
    if a.install and a.remove:
        raise core.JobbotError("use --install or --remove, not both")
    if a.remove:
        removed = schedule.remove()
        print("\n".join(f"removed {p}" for p in removed) or "no jobbot timer installed")
        return
    if a.install:
        for p in schedule.install(a.time, a.args):
            print(f"wrote {p}")
        print(f"enabled: runs daily at {a.time}. Status: systemctl --user list-timers {schedule.NAME}.timer")
        print(f"logs: journalctl --user -u {schedule.NAME}")
        print("To run while you are logged out: loginctl enable-linger $USER")
        return
    for name, text in schedule.units(a.time, a.args).items():
        print(f"# {schedule.unit_dir() / name}\n{text}")
    print("install with: python jobbot.py schedule --install"
          + (f" --time {a.time}" if a.time != "08:00" else ""))


def cmd_mcp(_):
    from agents import mcp_server
    mcp_server.serve()


def cmd_mcp_config(_):
    import json
    from agents import mcp_server
    cfg = mcp_server.client_config()
    server = cfg["mcpServers"]["jobbot"]
    print("Claude Desktop: merge into claude_desktop_config.json\n")
    print(json.dumps(cfg, indent=2))
    print("\nClaude Code:\n")
    env = "".join(f" -e {k}={shlex.quote(v)}" for k, v in server.get("env", {}).items())
    print(f"claude mcp add jobbot{env} -- {shlex.join([server['command'], *server['args']])}")


def cmd_gmail_auth(_):
    from agents import discover
    if discover.gmail_credentials(interactive=True) is None:
        raise core.JobbotError(f'Add your read-only OAuth client to {core.DATA / "credentials.json"} first')
    print('Gmail read-only authorization saved for job alerts and forwarded application updates')


def cmd_outlook_auth(_):
    from agents import outlook
    cfg = outlook.load_config()
    if cfg is None:
        raise core.JobbotError(f'Add {outlook.config_path()} with your Azure app client_id first '
                               '(docs/configuration.md, "Outlook rejections")')
    outlook.authorize(cfg)
    print('Outlook authorization saved (read-only mail); `python jobbot.py inbox` can now scan for rejections')


def cmd_inbox(a):
    if a.source == 'gmail':
        from agents import gmail_inbox
        r = gmail_inbox.scan(days=a.days, dry_run=a.dry_run)
        verb = 'would record' if a.dry_run else 'recorded'
        print(f"gmail: screened {r['screened']} email(s) from the configured forwarding address")
        for x in r['recorded']:
            job = x['job']
            print(f"  {verb} {x['outcome']}: {job['id']} {job['company']} - {job['title']} "
                  f"({x['date']}: {x['subject']})")
        for x in r['review']:
            print(f"  needs review: {x['date']}: {x['subject']} ({x['reason']})")
        if r['review'] and not a.dry_run:
            print(f"Review: {core.OUT / 'gmail_inbox_review.md'}")
        return
    from agents import outlook
    r = outlook.scan(days=a.days, dry_run=a.dry_run)
    if not r["configured"]:
        raise core.JobbotError(f'Outlook is not set up; add {outlook.config_path()} and run outlook-auth')
    verb = "would record" if a.dry_run else "recorded"
    print(f"outlook: screened {r['screened']} email(s) since {r['since']}, opened {r['opened']} from applied companies")
    for x in r["recorded"]:
        print(f"  {verb} rejected: {x['job_id']} {x['company']} - {x['title']} ({x['date']}: {x['subject']})")
    if r["review"]:
        where = "" if a.dry_run else f"; see {core.OUT / 'inbox_review.md'}"
        print(f"  {len(r['review'])} possible rejection(s) need your review{where}")
        for x in r["review"]:
            print(f"    {x['date']}: {x['subject']} ({x['reason']})")


def cmd_prescreen(a):
    from agents import prescreen
    ranked = prescreen.rank()
    for r in ranked[:a.top]:
        print(f"{r['job_id']}  {r['score']:>3}  {core.pay_band(r['comp_max']):<15} "
              f"{r['title']}, {r['company']}  ({'; '.join(r['reasons']) or 'no target match'})")
    print(f"{len(ranked)} unscored job(s); score the best with: python jobbot.py fit --top N")


def cmd_fit(a):
    from agents import fit
    if a.job_ids and a.top is not None:
        raise core.JobbotError("use either JOB_IDs or --top, not both")
    batch = fit.run(a.job_ids or None, top=a.top)
    for r in batch.results:
        why = r.get('reason') or '; '.join(r['blockers'])
        print(f"{r['job_id']}  {r['pay']:<15} {r['score']:>3}  {r['decision']}" + (f' — {why}' if why else ''))
    print(batch.summary())
    _pending_note()
    if batch.exit_code:
        sys.exit(batch.exit_code)


def cmd_add_jd(a):
    from agents import discover, fit
    text = Path(a.file).read_text() if a.file != "-" else sys.stdin.read()
    job_id = discover.add_manual(a.company, a.title, text, a.location, a.url, a.req_id)
    conn = core.connect()
    r = fit.score_job(conn, job_id)
    print(f"added {job_id}: fit {r['score']} -> {r['decision']}")
    if r.get('reason'):
        print(r['reason'])
        if r['decision'] == 'stale':
            raise core.JobbotError('Scoring incomplete; rerun fit for this job')
        return
    print(f"next: python jobbot.py packet {job_id}"
          + ("" if r["decision"] == "shortlist" else " --force   (fit said "
             f"{r['decision']}; --force builds it anyway unless it is blocked)"))


def cmd_packet(a):
    from agents import packet
    r = packet.build(a.job_id, skip_review=a.skip_review, offline=a.offline,
                     skip_panel=a.no_panel, force=a.force)
    print(f"{r['job_id']}: {r['status']}" + (f" ({r['reason']})" if r.get("reason") else ""))
    if r.get('unanswered'):
        print(f"{r['unanswered']} unanswered application question(s); see answers.md.")
    if r.get("dir"):
        print(f"Review the draft and reports in {r['dir']}/.")
        if r['status'] == 'ready_for_review':
            print(f"Happy with the wording? python jobbot.py approve {r['job_id']}")
            print(f"Submitted it yourself? python jobbot.py mark-applied {r['job_id']} --list-resumes")


def cmd_checks(a):
    sys.path.insert(0, str(core.ROOT))
    from checks import run_all
    results = run_all.run(core.job_dir(a.job_id), outreach=a.outreach, offline=a.offline)
    for name, probs in results.items():
        print(f"{'ok  ' if not probs else 'FAIL'} {name}")
        for p in probs:
            print(f"     - {p}")
    sys.exit(1 if run_all.failures(results) else 0)


def cmd_outreach(a):
    from agents import outreach
    r = outreach.run(a.job_id)
    print(f"drafted {r['drafted']} message(s)")
    for c in r.get("contacts", []):
        print(f"  contact {c['id']}: {c['name']} -> {c['file']}")
    if r.get("contacts"):
        print("Send them yourself, then: python jobbot.py mark-sent CONTACT_ID")


def cmd_approve(a):
    from agents import bank
    r = bank.promote(a.job_id)
    print(f"{a.job_id}: {r['added']} bullet(s) added to {core.display(r['path'])}, "
          f"{r['already_present']} already there. New drafts start from this wording.")


def cmd_mark_applied(a):
    from agents import bank, tracker
    with closing(core.connect()) as conn:
        core.get_job(conn, a.job_id)
        if a.list_resumes:
            docs = tracker.resume_versions(conn, a.job_id)
            for doc in docs:
                print(f"v{doc['version']}  sha256={doc['sha256']}  {doc['created_at']}  "
                      f"{core.private_path(doc['path'])}")
            if not docs:
                print('No archived résumés. Use --resume-file or --no-resume.')
            return
        if a.resume_version is None and a.resume_file is None and not a.no_resume:
            print(f'Choose what you actually sent: python jobbot.py mark-applied {a.job_id} --list-resumes')
            raise core.JobbotError('Specify --resume-version N, --resume-file PDF or --no-resume')
        doc_id = tracker.mark_applied(a.job_id, applied_on=a.date, resume_version=a.resume_version,
                                      resume_file=a.resume_file, no_resume=a.no_resume)
        doc = conn.execute('SELECT version, sha256, tagged_path FROM documents WHERE id=?', (doc_id,)).fetchone()
        print(f"{a.job_id}: application recorded — " + (
            f"résumé v{doc['version']} sha256={doc['sha256']}" if doc else 'no résumé recorded'))
        if doc and doc['tagged_path']:
            try:
                bank.promote(a.job_id, conn, submitted_doc_id=doc_id)
            except (core.JobbotError, OSError) as exc:
                core.warn(f'Application recorded, but wording was not promoted: {exc}')


def cmd_unskip(a):
    from agents import tracker
    tracker.unskip(a.job_id)
    print(f'{a.job_id}: returned to the scoring backlog')


def cmd_mark_sent(a):
    from agents import outreach
    outreach.mark_sent(a.contact_id)
    print(f"contact {a.contact_id}: sent (follow-up scheduled)")


def cmd_outcome(a):
    from agents import tracker
    tracker.record_outcome(a.job_id, a.outcome, a.note)
    print(f"{a.job_id}: {a.outcome}")
    if a.outcome == "interview":
        print(f"prepare: python jobbot.py prep {a.job_id}   (likely questions, stories, gaps, questions to ask)")
    print("If this outcome repeats a pattern, run the post-outcome playbook "
          "(skills/jobbot-mode/playbooks/post-outcome.md).")


def cmd_prep(a):
    from agents import prep
    path = prep.run(a.job_id, force=a.force)
    print(f"wrote {core.display(path)}")
    _pending_note()


def cmd_followups(a):
    from agents import tracker
    conn = core.connect()
    for f in tracker.due_followups(conn):
        who = f" with {f['contact_name']}" if f["contact_name"] else ""
        print(f"[{f['id']}] {f['due']} {f['company'] or ''}{who}: {f['note']}")
    if a.draft:
        for p in tracker.draft_nudges():
            print("drafted", p)


def cmd_jobs(a):
    conn = core.connect()
    where = "WHERE j.status=?" if a.status else ""
    rows = conn.execute(
        "SELECT j.id FROM jobs j LEFT JOIN fit f ON f.job_id=j.id "
        f"{where} ORDER BY {core.PAY_ORDER_SQL}, f.score DESC LIMIT 200",
        (a.status,) if a.status else ()).fetchall()
    _print_jobs([r["id"] for r in rows])


def _print_jobs(ids):
    conn = core.connect()
    for jid in ids:
        r = conn.execute("SELECT j.*, f.score FROM jobs j LEFT JOIN fit f ON f.job_id=j.id "
                         "WHERE j.id=?", (jid,)).fetchone()
        if r['comp_max'] is not None:
            pay = (f"${r['comp_min'] // 1000}-{r['comp_max'] // 1000}K"
                   if r['comp_min'] is not None else f"up to ${r['comp_max'] // 1000}K")
        else:
            pay = "pay n/a"
        print(f"{r['id']}  {pay:<13} {r['status']:<16} {str(r['score'] or ''):>3}  "
              f"{r['title']}, {r['company']}")


def _pending_note():
    n = len(core.pending_tasks())
    if n:
        print(f"\n{n} AI step(s) waiting for your coding assistant in {core.tasks_dir()} "
              "(answer them with your coding assistant, then re-run this command)")


def cmd_gaps(a):
    from agents import gaps
    if a.summary:
        print(gaps.summary())
        return
    r = gaps.run(a.job_ids or None, top=a.top)
    print(f"analyzed {len(r['analyzed'])} job(s)")
    for jid in r["analyzed"]:
        print(f"  out/{core.job_dir(jid).name}/gaps.md")
    if r["analyzed"]:
        print("summary: out/gaps/summary.md")
    _pending_note()


def cmd_dedupe(a):
    from agents import dedupe
    r = dedupe.run(dry_run=a.dry_run, likely=a.likely)
    for m in r["merged"]:
        print(f"{'would merge' if a.dry_run else 'merged'} ({m['strength']}) {m['label']}: "
              f"{', '.join(m['ids'])} [{', '.join(m['sources'])}]" + (f" -> {m['kept']}" if m.get("kept") else ""))
    for m in r["skipped"]:
        print(f"left alone {m['label']}: {', '.join(m['ids'])} ({m['reason']})")
    print(f"{len(r['merged'])} group(s) {'to merge' if a.dry_run else 'merged'}, {len(r['skipped'])} left for you")


def cmd_ingest(a):
    from agents import discover
    profile = core.load_profile()
    ids = discover.ingest_urls(core.connect(), a.urls, profile.get("targets", {}), "web",
                               core.min_salary(profile))
    print(f"{len(ids)} new job(s)")
    _print_jobs(discover.sort_by_pay(core.connect(), ids))
    _pending_note()


def cmd_master(a):
    from agents import master
    if a.draft:
        print(f"wrote {core.display(master.draft())}")
    posting_text = ''
    if a.for_job:
        from agents import versions
        conn = core.connect()
        try:
            a.family = versions.assign(conn, a.for_job)
            posting_text = core.get_job(conn, a.for_job)['raw_text'] or ''
        finally:
            conn.close()
        print(f"{a.for_job}: {versions.LABELS.get(a.family, a.family)} version")
    saved = master.load() if a.family == "all" else None
    if a.family == "all" and not saved:
        raise core.JobbotError('No saved master yet; run `job master --draft`')
    families = list(saved["families"]) if saved else [a.family]
    for fam in families:
        r = master.render(None if fam == 'full' else fam, posting_text=posting_text)
        bad = [f"{k}: {p}" for k, v in r["results"].items() for p in v]
        output = r['dir'] / 'resume.pdf'
        print(f"{r['dir'].name}/resume.pdf  " + ('all checks pass' if not bad else
              f"{len(bad)} problem(s)" + ('' if output.exists() else '; PDF withheld')))
        for b in bad:
            print("   -", b)


def cmd_version(a):
    from agents import versions
    conn = core.connect()
    if a.all:
        print(f"assigned a version to {versions.fill_missing(conn)} job(s)")
        return
    if not a.job_id:
        raise core.JobbotError("give a JOB_ID, or --all")
    if a.family:
        versions.override(conn, a.job_id, a.family)
    job = core.get_job(conn, a.job_id)
    if not job["resume_family"]:
        versions.assign(conn, a.job_id)
        job = core.get_job(conn, a.job_id)
    c = versions.classify(job["title"], job["raw_text"] or "")
    print(f"{a.job_id}: {versions.LABELS.get(job['resume_family'], job['resume_family'])} "
          f"({job['resume_family_source']})")
    print("  keyword scores: " + ", ".join(f"{f} {c['scores'][f]}" for f in versions.FAMILIES)
          + (f"; strongest: {', '.join(c['reasons'])}" if c['reasons'] else ""))
    if job["resume_family_source"] != "manual":
        print(f"  override: python jobbot.py version {a.job_id} " + "|".join(versions.FAMILIES))


def cmd_sheet(_):
    from agents import sheet
    r = sheet.build()
    print(f"{r['rows']} job(s) -> {core.display(r['path'])}")
    for jid in r["recorded_applied"]:
        print(f"  recorded as applied (from the sheet): {jid}")
    for jid, message in r.get('errors', {}).items():
        core.warn(f"sheet {jid}: {message}")


def cmd_privacy(a):
    from agents import privacy
    if a.install_hook:
        for hook in privacy.install_hook():
            print(f"installed {hook}")
        print("every `git commit` and `git push` now runs the scan")
        return
    if a.public_range:
        commits = privacy._git(core.ROOT, 'rev-list', a.public_range, '--').splitlines()
        problems = privacy.scan_commits(commits, core.ROOT, {})
    else:
        problems = (privacy.scan_push(sys.stdin.read(), remote_name=a.remote) if a.push else
                    privacy.scan_staged() if a.staged else privacy.run())
    for p in problems:
        print("  -", p)
    print("no personal details in tracked files" if not problems
          else f"{len(problems)} line(s) to clean before pushing")
    sys.exit(1 if problems else 0)


def cmd_tasks(a):
    from agents import schemas
    d = core.tasks_dir()
    if a.check:
        bad = 0
        for ans in sorted(d.glob("*.answer.json")) if d.exists() else []:
            task = d / ans.name.replace(".answer.json", ".task.md")
            name = task.read_text().split("-> ", 1)[1].split("\n", 1)[0].strip() \
                if task.exists() else None
            try:
                getattr(schemas, name).model_validate_json(ans.read_text())
            except Exception as e:
                bad += 1
                print(f"INVALID {ans.name}: {str(e)[:300]}")
        print("all answers valid" if not bad else f"{bad} invalid answer(s)")
        sys.exit(1 if bad else 0)
    pending = core.pending_tasks()
    if not pending:
        print("no pending tasks")
    for t in pending:
        print(f"{core.display(t)}  {t.read_text().splitlines()[0][2:]}")


def cmd_weekly(_):
    from agents import tracker
    print(tracker.weekly_review())


def cmd_eval(a):
    from agents import evals
    expected = 1 if a.action == 'run' else 2
    if len(a.labels) != expected:
        raise core.JobbotError(f'eval {a.action} expects {expected} label(s)')
    if a.action == "run":
        evals.run(a.labels[0])
    else:
        print(evals.compare(a.labels[0], a.labels[1]))


COMMAND_GROUPS = {
    'job': {'list': 'jobs', 'add': 'add-jd', 'applied': 'mark-applied', 'sent': 'mark-sent',
            **{name: name for name in ('fit', 'prescreen', 'packet', 'approve', 'checks', 'outreach',
                                       'outcome', 'prep', 'followups', 'gaps', 'version', 'master', 'unskip')}},
    'sync': {name: name for name in ('discover', 'simplify', 'boards', 'browse', 'ingest', 'gmail-auth',
                                     'outlook-auth', 'inbox',
                                     'dedupe', 'sheet', 'obsidian')},
    'ops': {name: name for name in ('init', 'doctor', 'demo', 'weekly', 'eval', 'privacy', 'backup',
                                    'migrate-private', 'schedule', 'mcp', 'mcp-config', 'tasks')},
}
COMMAND_HELP = {
    'init': 'initialize the private workspace', 'discover': 'import from configured posting sources',
    'fit': 'score the fit of saved postings', 'add-jd': 'import a saved job description',
    'packet': 'draft and review an application packet', 'approve': 'record your packet approval or revision request',
    'checks': 'run deterministic packet checks', 'outreach': 'draft outreach (never send)',
    'mark-applied': 'record an application you submitted', 'mark-sent': 'record outreach you sent',
    'outcome': 'record a response, interview, or other outcome', 'followups': 'list follow-ups and draft reminders',
    'jobs': 'list jobs by pay', 'weekly': 'summarize your application funnel', 'eval': 'run or compare saved evaluations',
    'gaps': 'identify evidence and skills gaps', 'ingest': 'import public ATS posting URLs',
    'sheet': 'sync the application spreadsheet', 'master': 'draft or render a resume family',
    'privacy': 'inspect Git files and commits for private data', 'tasks': 'list or validate manual tasks',
}


def main(argv=None):
    p = argparse.ArgumentParser(prog="jobbot", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    args = list(sys.argv[1:] if argv is None else argv)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, description in {'job': 'track jobs and prepare applications', 'sync': 'import and sync sources',
                              'ops': 'manage the workspace'}.items():
        group = sub.add_parser(name, help=description, description=description)
        group.add_argument('command', choices=COMMAND_GROUPS[name])
    if args and args[0] in COMMAND_GROUPS and len(args) > 1:
        mapped = COMMAND_GROUPS[args[0]].get(args[1])
        if mapped:
            args = [mapped, *args[2:]]

    sub.add_parser("init", help=COMMAND_HELP["init"], description=COMMAND_HELP["init"]).set_defaults(fn=cmd_init)
    sub.add_parser("doctor", help="check the setup; read-only").set_defaults(fn=cmd_doctor)
    sub.add_parser('demo', help='run an isolated offline example with recorded fixture answers').set_defaults(fn=cmd_demo)
    sub.add_parser('gmail-auth', help='authorize read-only Gmail access interactively').set_defaults(fn=cmd_gmail_auth)
    sub.add_parser('outlook-auth', help='authorize read-only Outlook access (device code sign-in)').set_defaults(fn=cmd_outlook_auth)
    s = sub.add_parser('inbox', help='record application updates from Gmail forwards or Outlook (read-only mail)')
    s.set_defaults(fn=cmd_inbox); s.add_argument('--dry-run', action='store_true', help='report without recording')
    s.add_argument('--source', choices=('outlook', 'gmail'), default='outlook')
    s.add_argument('--days', type=int, default=60, help='lookback window (Outlook only uses it on the first run)')
    s = sub.add_parser("discover", help=COMMAND_HELP["discover"], description=COMMAND_HELP["discover"]); s.set_defaults(fn=cmd_discover)
    s.add_argument("--no-web", action="store_true"); s.add_argument("--no-alerts", action="store_true")
    s.add_argument("--no-simplify", action="store_true", help="skip the SimplifyJobs lists")
    s = sub.add_parser("simplify", help="new-grad/internship postings from the SimplifyJobs GitHub lists")
    s.set_defaults(fn=cmd_simplify); s.add_argument("--dry-run", action="store_true",
                                                    help="count matches without fetching or saving")
    s = sub.add_parser("prescreen", help="rank the unscored backlog by titles and keywords (no AI)")
    s.set_defaults(fn=cmd_prescreen); s.add_argument("--top", type=int, default=25)
    s = sub.add_parser("boards", help="suggest Greenhouse/Lever/Ashby boards seen on Simplify or in a saved page")
    s.set_defaults(fn=cmd_boards); s.add_argument("--top", type=int, default=20)
    s.add_argument("--all", action="store_true", help="include boards with no listing matching your targets")
    s.add_argument("--from", dest="from_file", metavar="FILE",
                   help="read links from a saved page or text file (- for stdin) instead of Simplify")
    s = sub.add_parser("browse", help="job-site searches for your assistant to read in its own browser")
    s.set_defaults(fn=cmd_browse)
    s = sub.add_parser("fit", help=COMMAND_HELP["fit"], description=COMMAND_HELP["fit"]); s.set_defaults(fn=cmd_fit); s.add_argument("job_ids", nargs="*")
    s.add_argument("--top", type=int, help="score only the N best pre-screened backlog jobs")
    s = sub.add_parser("add-jd", help=COMMAND_HELP["add-jd"], description=COMMAND_HELP["add-jd"]); s.set_defaults(fn=cmd_add_jd)
    s.add_argument("file", help="text file with the job description, or - for stdin")
    s.add_argument("--company", required=True); s.add_argument("--title", required=True)
    s.add_argument("--location", default=""); s.add_argument("--url", default="")
    s.add_argument("--req-id", default="")
    s = sub.add_parser("packet", help=COMMAND_HELP["packet"], description=COMMAND_HELP["packet"]); s.set_defaults(fn=cmd_packet); s.add_argument("job_id")
    s.add_argument("--skip-review", action="store_true"); s.add_argument("--offline", action="store_true")
    s.add_argument("--no-panel", action="store_true", help="skip the advisory critique")
    s.add_argument("--force", action="store_true",
                   help="override only a fit-based skip, not manual skip, blocked posting or salary floor")
    s = sub.add_parser("approve", help=COMMAND_HELP["approve"], description=COMMAND_HELP["approve"]); s.set_defaults(fn=cmd_approve); s.add_argument("job_id")
    s = sub.add_parser("checks", help=COMMAND_HELP["checks"], description=COMMAND_HELP["checks"]); s.set_defaults(fn=cmd_checks); s.add_argument("job_id")
    s.add_argument("--offline", action="store_true"); s.add_argument("--outreach", action="store_true")
    s = sub.add_parser("outreach", help=COMMAND_HELP["outreach"], description=COMMAND_HELP["outreach"]); s.set_defaults(fn=cmd_outreach); s.add_argument("job_id")
    s = sub.add_parser("mark-applied", help=COMMAND_HELP["mark-applied"], description=COMMAND_HELP["mark-applied"]); s.set_defaults(fn=cmd_mark_applied); s.add_argument("job_id")
    submitted = s.add_mutually_exclusive_group()
    submitted.add_argument('--list-resumes', action='store_true', help='list archived versions and hashes without recording')
    submitted.add_argument('--resume-version', type=int, metavar='N')
    submitted.add_argument('--resume-file', type=Path, metavar='PDF')
    submitted.add_argument('--no-resume', action='store_true', help='record the application without linking a résumé')
    s.add_argument('--date', metavar='YYYY-MM-DD', help='date you submitted (default: today)')
    s = sub.add_parser('unskip', help='return a manually skipped job to the backlog')
    s.set_defaults(fn=cmd_unskip); s.add_argument('job_id')
    s = sub.add_parser("mark-sent", help=COMMAND_HELP["mark-sent"], description=COMMAND_HELP["mark-sent"]); s.set_defaults(fn=cmd_mark_sent)
    s.add_argument("contact_id", type=int)
    s = sub.add_parser("outcome", help=COMMAND_HELP["outcome"], description=COMMAND_HELP["outcome"]); s.set_defaults(fn=cmd_outcome); s.add_argument("job_id")
    s.add_argument("outcome", choices=["responded", "interview", "rejected", "offer", "closed"])
    s.add_argument("--note", default="")
    s = sub.add_parser("prep", help="interview prep packet for a job at the interview stage")
    s.set_defaults(fn=cmd_prep); s.add_argument("job_id")
    s.add_argument("--force", action="store_true", help="prepare before an interview is recorded")
    s = sub.add_parser("followups", help=COMMAND_HELP["followups"], description=COMMAND_HELP["followups"]); s.set_defaults(fn=cmd_followups)
    s.add_argument("--draft", action="store_true")
    s = sub.add_parser("jobs", help=COMMAND_HELP["jobs"], description=COMMAND_HELP["jobs"]); s.set_defaults(fn=cmd_jobs); s.add_argument("--status", choices=core.STATUSES)
    sub.add_parser("weekly", help=COMMAND_HELP["weekly"], description=COMMAND_HELP["weekly"]).set_defaults(fn=cmd_weekly)
    s = sub.add_parser("eval", help=COMMAND_HELP["eval"], description=COMMAND_HELP["eval"]); s.set_defaults(fn=cmd_eval)
    s.add_argument("action", choices=["run", "compare"]); s.add_argument("labels", nargs="+")
    s = sub.add_parser("gaps", help=COMMAND_HELP["gaps"], description=COMMAND_HELP["gaps"]); s.set_defaults(fn=cmd_gaps); s.add_argument("job_ids", nargs="*")
    s.add_argument("--top", type=int, default=10); s.add_argument("--summary", action="store_true")
    s = sub.add_parser("dedupe", help="merge duplicate jobs found by more than one source")
    s.set_defaults(fn=cmd_dedupe); s.add_argument("--dry-run", action="store_true")
    s.add_argument("--likely", action="store_true", help="also merge likely matches (same company, title, city)")
    s = sub.add_parser("ingest", help=COMMAND_HELP["ingest"], description=COMMAND_HELP["ingest"]); s.set_defaults(fn=cmd_ingest); s.add_argument("urls", nargs="+")
    sub.add_parser("sheet", help=COMMAND_HELP["sheet"], description=COMMAND_HELP["sheet"]).set_defaults(fn=cmd_sheet)
    s = sub.add_parser("master", help=COMMAND_HELP["master"], description=COMMAND_HELP["master"]); s.set_defaults(fn=cmd_master)
    s.add_argument("--draft", action="store_true", help="(re)write data/master_resume.yaml")
    s.add_argument("--family", default="full", help="a family in the saved master, or full / all")
    s.add_argument("--for", dest="for_job", metavar="JOB_ID", help="the version chosen for this job")
    s = sub.add_parser("version", help="resume version per job: perception | rl | robotics_swe | ml")
    s.set_defaults(fn=cmd_version); s.add_argument("job_id", nargs="?")
    s.add_argument("family", nargs="?", help="override, or auto to drop the override")
    s.add_argument("--all", action="store_true", help="assign versions to jobs that have none")
    s = sub.add_parser("privacy", help=COMMAND_HELP["privacy"], description=COMMAND_HELP["privacy"]); s.set_defaults(fn=cmd_privacy)
    s.add_argument("--install-hook", action="store_true", help="scan before every git commit and push")
    s.add_argument('--push', action='store_true', help='scan outgoing commits from pre-push stdin')
    s.add_argument('--remote', help='with --push: remote name (the pre-push hook passes it)')
    s.add_argument('--public-range', metavar='REVISION_RANGE', help='CI: scan commit objects without a private profile')
    s.add_argument('--staged', action='store_true', help='scan staged files (pre-commit hook)')
    s = sub.add_parser("backup", help="encrypted backup of the private folder (gpg or age)")
    s.set_defaults(fn=cmd_backup); s.add_argument("--to"); s.add_argument("--recipient")
    s.add_argument("--keep", type=int, help="prune older jobbot backups after a successful write")
    s.add_argument("--passphrase-file"); s.add_argument("--verify", action="store_true",
                                                        help="decrypt to a pipe and check the archive")
    s = sub.add_parser('migrate-private', help='move personal files out of the code checkout')
    s.set_defaults(fn=cmd_migrate_private); s.add_argument('--dry-run', action='store_true')
    s = sub.add_parser("obsidian", help="write one Obsidian note per job (data/connectors.yaml)")
    s.set_defaults(fn=cmd_obsidian); s.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("schedule", help="daily run_daily.py via a systemd user timer")
    s.set_defaults(fn=cmd_schedule); s.add_argument("--install", action="store_true")
    s.add_argument("--remove", action="store_true"); s.add_argument("--time", default="08:00")
    s.add_argument("--args", default=None, help='run_daily.py options (default "--no-packets --fit-top 20")')
    sub.add_parser("mcp", help="serve jobbot tools over MCP (stdio)").set_defaults(fn=cmd_mcp)
    sub.add_parser("mcp-config", help="print MCP client configuration").set_defaults(fn=cmd_mcp_config)
    s = sub.add_parser("tasks", help=COMMAND_HELP["tasks"], description=COMMAND_HELP["tasks"]); s.set_defaults(fn=cmd_tasks)
    s.add_argument("--check", action="store_true")

    a = p.parse_args(args)
    if a.cmd in COMMAND_GROUPS:
        p.error(f"choose a command for {a.cmd}")
    try:
        if a.fn in {cmd_discover, cmd_boards, cmd_simplify, cmd_ingest, cmd_fit, cmd_packet,
                    cmd_obsidian, cmd_sheet, cmd_dedupe, cmd_add_jd, cmd_backup, cmd_mark_applied, cmd_approve}:
            with core.workflow_lock():
                a.fn(a)
        else:
            a.fn(a)
    except core.ManualTaskPending as e:
        command = shlex.join(['python', 'jobbot.py', *(sys.argv[1:] if argv is None else argv)])
        print(f"{e}\nAnswer the pending tasks in {core.tasks_dir()} with your coding assistant, "
              f"then re-run: {command}")
        _pending_note()
        sys.exit(3)
    except core.JobbotError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
