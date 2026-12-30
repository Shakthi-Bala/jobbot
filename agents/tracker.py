"""Tracker and scheduler: plain software, no AI except optional follow-up drafts.

Daily log, follow-ups, outcomes, and the weekly funnel report.
"""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from . import core, discover
from .schemas import Rewrite

OUTCOMES = ("applied", "responded", "interview", "rejected", "offer", "closed")


def _editable_job(conn, job_id: str):
    job = core.get_job(conn, job_id)
    if job['status'] in OUTCOMES or not discover.may_reopen(conn, job_id):
        raise core.JobbotError('Application history is recorded; draft actions are disabled')
    return job


def edit_draft(job_id: str, *, changes: str | None = None) -> None:
    """Dashboard draft actions cannot overwrite recorded application outcomes."""
    with closing(core.connect()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        job = _editable_job(conn, job_id)
        if changes is not None:
            if job['status'] == 'below_salary_floor':
                raise core.JobbotError('Posting is below your salary floor; update your targets first')
            if core.manually_skipped(conn, job_id):
                raise core.JobbotError('This job was manually skipped; unskip it first')
            if not changes.strip():
                raise core.JobbotError('Requested changes cannot be empty')
            core.write_private(core.job_dir(job_id, conn) / 'requested_changes.md', changes.strip() + '\n')
        else:
            conn.execute("INSERT INTO actions (job_id, actor, action, detail, at) "
                         "VALUES (?, 'me', 'skip', 'skipped from dashboard', ?)", (job_id, core.now()))
        conn.execute('UPDATE jobs SET status=? WHERE id=?',
                     ('shortlisted' if changes is not None else 'skipped', job_id))
    core.log_decision('me', job_id, 'request_changes' if changes is not None else 'skip',
                      changes.strip() if changes is not None else 'skipped from dashboard')


def unskip(job_id: str) -> None:
    with closing(core.connect()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        _editable_job(conn, job_id)
        if not core.manually_skipped(conn, job_id):
            raise core.JobbotError('This job has no manual skip to undo')
        conn.execute("INSERT INTO actions (job_id, actor, action, at) VALUES (?, 'me', 'unskip', ?)",
                     (job_id, core.now()))
        conn.execute('DELETE FROM fit WHERE job_id=?', (job_id,))
        conn.execute("UPDATE jobs SET status='discovered' WHERE id=?", (job_id,))
    core.log_decision('me', job_id, 'unskip', 'returned to the scoring backlog')


def resume_versions(conn, job_id: str) -> list:
    return conn.execute("SELECT * FROM documents WHERE job_id=? AND kind='resume' "
                        "ORDER BY version DESC, id DESC", (job_id,)).fetchall()


def mark_applied(job_id: str, applied_on: str | None = None, *, resume_version: int | None = None,
                 resume_file: Path | None = None, no_resume: bool = False) -> int | None:
    """Record an application once, against the selected immutable resume (if any)."""
    if sum((resume_version is not None, resume_file is not None, no_resume)) > 1:
        raise core.JobbotError('Select one of --resume-version, --resume-file or --no-resume')
    try:
        submitted = date.fromisoformat(applied_on or core.today())
    except ValueError as invalid_date:
        raise core.JobbotError('Date applied must be an ISO date (YYYY-MM-DD)') from invalid_date
    if submitted > date.fromisoformat(core.today()) + timedelta(days=1):
        raise core.JobbotError('Date applied cannot be in the future beyond the one-day timezone allowance')
    with closing(core.connect()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        job = core.get_job(conn, job_id)
        existing = conn.execute("SELECT a.doc_id, d.version, d.sha256 FROM actions a "
                                "LEFT JOIN documents d ON d.id=a.doc_id "
                                "WHERE a.job_id=? AND a.action='applied' ORDER BY a.id LIMIT 1",
                                (job_id,)).fetchone()
        file_digest = _submitted_pdf_hash(resume_file) if resume_file is not None else None
        if existing:
            if ((resume_version is not None and resume_version != existing['version'])
                    or (file_digest and file_digest != existing['sha256'])
                    or (no_resume and existing['doc_id'] is not None)):
                raise core.JobbotError('Application already recorded with a different résumé; history was not changed')
            return existing['doc_id']
        if job['status'] in ('responded', 'interview', 'rejected', 'offer') or not discover.may_reopen(conn, job_id):
            raise core.JobbotError(f"Job is already {job['status']} or has recorded history; "
                                   'marking applied cannot overwrite that outcome')
        versions = resume_versions(conn, job_id)
        if resume_version is not None:
            doc = next((d for d in versions if d['version'] == resume_version), None)
            if doc is None:
                raise core.JobbotError(f'No archived resume v{resume_version} for {job_id}')
        elif resume_file is not None:
            doc = next((d for d in versions if d['sha256'] == file_digest), None)
            if doc is None:
                try:
                    doc_id = core.record_document(conn, job_id, 'resume', resume_file, commit=False)
                except OSError as exc:
                    raise core.JobbotError('Could not archive submitted PDF') from exc
                doc = conn.execute('SELECT * FROM documents WHERE id=?', (doc_id,)).fetchone()
                if doc['sha256'] != file_digest:
                    raise core.JobbotError('Submitted PDF changed while being archived; try again')
        elif no_resume:
            doc = None
        else:
            draft = core.job_dir(job_id, conn, create=False) / 'resume.pdf'
            if versions or draft.exists():
                raise core.JobbotError('Select the submitted --resume-version or --resume-file, or confirm --no-resume')
            doc = None
        if doc:
            path = core.private_path(doc['path'])
            if not path.is_file() or core.sha256_file(path) != doc['sha256']:
                raise core.JobbotError('Recorded resume bytes are missing or changed; restore the archived PDF first')
        detail = f"resume v{doc['version']} sha256={doc['sha256']}" if doc else 'no resume on file'
        conn.execute("INSERT INTO actions (job_id, actor, action, detail, doc_id, at) "
                     "VALUES (?, 'me', 'applied', ?, ?, ?)",
                     (job_id, detail, doc['id'] if doc else None, submitted.isoformat() if applied_on else core.now()))
        conn.execute("UPDATE jobs SET status='applied' WHERE id=?", (job_id,))
        conn.execute("INSERT INTO followups (job_id, due, note) VALUES (?,?,?)",
                     (job_id, (submitted + timedelta(days=10)).isoformat(), 'Check application status / nudge recruiter'))
        return doc['id'] if doc else None


def _submitted_pdf_hash(path: Path) -> str:
    try:
        with path.open('rb') as source:
            if path.suffix.lower() != '.pdf' or source.read(5) != b'%PDF-':
                raise core.JobbotError('--resume-file must be the submitted PDF')
        return core.sha256_file(path)
    except OSError as exc:
        raise core.JobbotError('Could not read submitted PDF') from exc


def record_outcome(job_id: str, outcome: str, note: str = "", *, actor: str = "me",
                   expected_status: str | None = None) -> bool:
    if outcome not in OUTCOMES[1:]:
        raise core.JobbotError(f"outcome must be one of {OUTCOMES[1:]}")
    with closing(core.connect()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        job = core.get_job(conn, job_id)
        if expected_status is not None and job['status'] != expected_status:
            return False
        conn.execute("INSERT INTO actions (job_id, actor, action, detail, at) VALUES (?, ?, ?, ?, ?)",
                     (job_id, actor, outcome, note, core.now()))
        conn.execute('UPDATE jobs SET status=? WHERE id=?', (outcome, job_id))
        if outcome in ('rejected', 'closed'):
            conn.execute('UPDATE followups SET done=1 WHERE job_id=?', (job_id,))
    core.log_decision(actor, job_id, outcome, note)
    return True


def due_followups(conn, on: str | None = None) -> list:
    on = on or core.today()
    return conn.execute(
        "SELECT f.*, j.company, j.title, c.name AS contact_name, c.channel "
        "FROM followups f LEFT JOIN jobs j ON j.id=f.job_id "
        "LEFT JOIN contacts c ON c.id=f.contact_id "
        "WHERE f.done=0 AND f.due <= ? ORDER BY f.due", (on,)).fetchall()


def complete_followup(followup_id: int) -> None:
    conn = core.connect()
    conn.execute("UPDATE followups SET done=1 WHERE id=?", (followup_id,))
    conn.commit()


def draft_nudges() -> list[str]:
    """follow-up playbook: draft short nudges for due contact follow-ups. You send."""
    conn = core.connect()
    profile = core.load_profile()
    paths = []
    for f in due_followups(conn):
        if not f["contact_id"]:
            continue
        d = core.job_dir(f["job_id"], conn) / "outreach"
        original = d / f"{core.slugify(f['contact_name'])}.md"
        if not original.exists():
            continue
        out = d / f"{core.slugify(f['contact_name'])}.followup.md"
        if out.exists():
            continue
        r = core.llm_json(
            "outreach", core.system_prompt("outreach"),
            "Write a 2-3 sentence follow-up to the message below, sent about a week later. "
            "Add no new claims. No guilt-tripping. Plain text body only.\n\n"
            f"Banned phrases: {profile.get('preferences', {}).get('banned_phrases', [])}\n\n"
            + original.read_text(), Rewrite, max_tokens=2000)
        out.write_text(r.text.strip() + "\n")
        paths.append(str(out))
    return paths


def missing_packet_files(conn, job_id: str, folder: Path) -> tuple[bool, bool]:
    draft_missing = not all((folder / name).is_file() for name in ('meta.json', 'resume.pdf', 'answers.md'))
    archive = conn.execute("SELECT path FROM documents WHERE job_id=? AND kind='resume' "
                           "ORDER BY version DESC, id DESC LIMIT 1", (job_id,)).fetchone()
    archive_missing = not archive or not archive[0] or not core.private_path(archive[0]).is_file()
    return draft_missing, archive_missing


def packet_queues(conn) -> tuple[list[dict], list[dict]]:
    """Read readiness consistently, including packets made before the status fix."""
    ready: list[dict] = []
    needs: list[dict] = []
    for row in conn.execute("SELECT id, title, company, status FROM jobs WHERE active=1 "
                            "AND status IN ('ready_for_review','needs_input')"):
        folder = core.job_dir(row['id'], conn, create=False)
        count = core.unanswered_questions(folder)
        missing = row['status'] == 'ready_for_review' and any(missing_packet_files(conn, row['id'], folder))
        issue = ('Packet files missing — restore or rebuild' if missing else
                 f'{count} unanswered application question(s)' if count else 'see packet findings')
        item = {**dict(row), 'folder': folder.name, 'unanswered': count, 'issue': issue}
        (needs if missing or count or row['status'] == 'needs_input' else ready).append(item)
    return ready, needs


def daily_log(new_ids: list[str], packets: list[dict]) -> str:
    conn = core.connect()
    soon = (date.fromisoformat(core.today()) + timedelta(days=7)).isoformat()
    lines = [f"# jobbot daily log: {core.today()}", ""]

    lines += ["## New shortlist", ""]
    new = set(new_ids)
    rows = conn.execute(
        "SELECT j.id, j.company, j.title, j.location, j.url, j.comp_max, f.score FROM jobs j "
        "JOIN fit f ON f.job_id=j.id WHERE j.active=1 AND j.status='shortlisted' "
        f"ORDER BY {core.PAY_ORDER_SQL}, f.score DESC").fetchall()
    lines += [f"- {'**new** ' if r['id'] in new else ''}{core.pay_band(r['comp_max'])} · "
              f"fit {r['score']} · {r['title']}, "
              f"{r['company']} ({r['location']}) `{r['id']}` {r['url'] or ''}"
              for r in rows] or ["- none"]

    lines += ["", "## Packets ready for your review", ""]
    ready, needs = packet_queues(conn)
    lines += [f"- {r['title']}, {r['company']}: out/{r['folder']}/" for r in ready] or ['- none']
    lines += ['', '## Packets that need your input', '']
    lines += [f"- `{r['id']}`: {r['title']}, {r['company']} — {r['issue']}"
              for r in needs] or ['- none']
    reported = {r['id'] for r in needs}
    stuck = [p for p in packets if p.get('status') != 'ready_for_review' and p['job_id'] not in reported]
    if stuck:
        lines += ["", "## Packets that stopped", ""]
        lines += [f"- `{p['job_id']}`: {p['status']}: {p.get('reason', '')}" for p in stuck]

    lines += ["", "## Deadlines in the next 7 days", ""]
    rows = conn.execute(
        "SELECT company, title, deadline FROM jobs WHERE deadline IS NOT NULL AND deadline <= ? "
        "AND deadline >= ? AND status NOT IN ('applied','rejected','closed','skipped','blocked','below_salary_floor')",
        (soon, core.today())).fetchall()
    lines += [f"- {r['deadline']}: {r['title']}, {r['company']}" for r in rows] or ["- none"]

    lines += ["", "## Follow-ups due", ""]
    lines += [f"- {f['due']}: {f['note']} ({f['company'] or ''})" for f in due_followups(conn)] \
        or ["- none"]
    from . import browse
    note = browse.reminder(conn)
    if note:
        lines += ["", "## Not covered by this run", ""] + [f"- {n}" for n in note.splitlines()]
    text = "\n".join(lines) + "\n"
    (core.DATA / "daily_log.md").write_text(text)
    return text


REPLY = ("responded", "interview", "offer", "rejected")
INTERVIEW = ("interview", "offer")
SMALL_SAMPLE = 5


def _role_type(title: str, titles: list[str]) -> str:
    low = (title or "").lower()
    return next((t for t in titles if t.lower() in low), "other")


def applications(conn) -> list[dict]:
    """Every job you applied to, with what happened after (from the action log)."""
    from . import versions
    rows = conn.execute("SELECT j.*, MIN(a.at) AS applied_at FROM jobs j JOIN actions a ON a.job_id=j.id "
                        "WHERE a.action='applied' GROUP BY j.id").fetchall()
    out = []
    for r in rows:
        acts = conn.execute("SELECT action, at FROM actions WHERE job_id=? AND at >= ? ORDER BY at",
                            (r["id"], r["applied_at"])).fetchall()
        kinds = {a["action"] for a in acts}
        first_reply = next((a["at"] for a in acts if a["action"] in REPLY), None)
        days = None
        if first_reply:
            # Backdated applications store a plain date; compare calendar days only.
            days = (date.fromisoformat(first_reply[:10]) - date.fromisoformat(r["applied_at"][:10])).days
        out.append({"id": r["id"], "title": r["title"], "source": r["source"] or "unknown",
                    "pay": core.pay_band(r["comp_max"]),
                    "version": r["resume_family"] or versions.classify(r["title"], r["raw_text"] or "")["family"],
                    "replied": bool(kinds & set(REPLY)), "interview": bool(kinds & set(INTERVIEW)),
                    "offer": "offer" in kinds, "days_to_reply": days})
    return out


def outcome_stats(conn, profile: dict) -> list[str]:
    """Response and interview rates by source, pay band, résumé version and role type."""
    apps = applications(conn)
    lines = ["## Outcomes (all time)", ""]
    if not apps:
        return lines + ["No applications recorded yet (`python jobbot.py mark-applied JOB_ID`).", ""]
    waits = sorted(a["days_to_reply"] for a in apps if a["days_to_reply"] is not None)
    replied = sum(a["replied"] for a in apps)
    lines.append(f"{len(apps)} applied, {replied} replied ({replied / len(apps):.0%}), "
                 f"{sum(a['interview'] for a in apps)} reached interview, {sum(a['offer'] for a in apps)} offer(s)"
                 + (f"; median {waits[len(waits) // 2]} day(s) to first reply" if waits else "") + ".")
    lines += [f"Rows with fewer than {SMALL_SAMPLE} applications are marked *; don't tune on them.", ""]
    titles = profile.get("targets", {}).get("titles", []) or []
    order = {"pay band": [label for _, label in core.PAY_BANDS] + ["pay not listed"]}
    for label, key in (("source", lambda a: a["source"]), ("pay band", lambda a: a["pay"]),
                       ("résumé version", lambda a: a["version"]),
                       ("role type", lambda a: _role_type(a["title"], titles))):
        groups: dict[str, list] = {}
        for a in apps:
            groups.setdefault(key(a), []).append(a)
        rank = order.get(label)
        names = sorted(groups, key=lambda g: (rank.index(g) if rank and g in rank else 99, -len(groups[g]), g))
        lines += [f"### By {label}", "", f"| {label} | applied | replied | interview | reply rate | interview rate |",
                  "|---|---|---|---|---|---|"]
        for g in names:
            xs = groups[g]
            n, rep, inter = len(xs), sum(x["replied"] for x in xs), sum(x["interview"] for x in xs)
            lines.append(f"| {g}{'*' if n < SMALL_SAMPLE else ''} | {n} | {rep} | {inter} | "
                         f"{rep / n:.0%} | {inter / n:.0%} |")
        lines.append("")
    return lines


def weekly_review() -> str:
    """Funnel, then outcome rates by source, pay band, résumé version and role type."""
    conn = core.connect()
    since = (date.fromisoformat(core.today()) - timedelta(days=7)).isoformat()
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    discovered = q("SELECT COUNT(*) FROM jobs WHERE first_seen >= ?", since)
    shortlisted = q("SELECT COUNT(*) FROM fit WHERE decision='shortlist' AND created_at >= ?", since)
    applied = q("SELECT COUNT(*) FROM actions WHERE action='applied' AND at >= ?", since)
    responses = q("SELECT COUNT(DISTINCT job_id) FROM actions WHERE action IN "
                  "('responded','interview','offer','rejected') AND at >= ?", since)

    lines = [f"# Weekly review: week ending {core.today()}", "",
             "## Funnel (last 7 days)", "",
             f"discovered {discovered} -> shortlisted {shortlisted} -> applied {applied} "
             f"-> responses {responses}", ""]

    profile = core.load_profile()
    lines += outcome_stats(conn, profile)

    scores = conn.execute(
        "SELECT f.score, EXISTS(SELECT 1 FROM actions a WHERE a.job_id=f.job_id AND a.action IN "
        "('responded','interview','offer')) AS positive FROM fit f "
        "WHERE EXISTS(SELECT 1 FROM actions a WHERE a.job_id=f.job_id AND a.action='applied')"
    ).fetchall()
    threshold = profile.get("targets", {}).get("min_fit_score", 70)
    lines += ["## Threshold tuning", ""]
    if len(scores) < 10:
        lines.append(f"Only {len(scores)} applications with outcomes; keep min_fit_score at "
                     f"{threshold} until there are at least 10.")
    else:
        pos = [s["score"] for s in scores if s["positive"]]
        neg = [s["score"] for s in scores if not s["positive"]]
        avg = lambda xs: sum(xs) / len(xs) if xs else float("nan")
        lines.append(f"Mean fit score: positive responses {avg(pos):.0f}, others {avg(neg):.0f}. "
                     f"Current threshold {threshold}.")
        if pos and min(pos) > threshold + 5:
            lines.append(f"No positive response below {min(pos)}; consider raising the threshold.")
    text = "\n".join(lines) + "\n"
    (core.DATA / "weekly_review.md").write_text(text)
    return text


def pipeline_counts(conn) -> dict[str, int]:
    return {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")}


def fit_row(conn, job_id: str) -> dict | None:
    r = conn.execute("SELECT * FROM fit WHERE job_id=?", (job_id,)).fetchone()
    if not r:
        return None
    out = dict(r)
    for k in ("strengths_json", "gaps_json", "restrictions_json", "unknowns_json", "questions_json"):
        out[k.removesuffix("_json")] = json.loads(r[k] or "[]")
    return out
