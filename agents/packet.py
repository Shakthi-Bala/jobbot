"""Build a reviewed packet, with durable checkpoints for manual-mode resumption."""
from __future__ import annotations

import hashlib
import json
import sys
import httpx
from pathlib import Path

from . import core, discover, panel, review, tailor

sys.path.insert(0, str(core.ROOT))
from checks import run_all  # noqa: E402

MAX_FIX_LOOPS = 2
RECORDED_STATUSES = ("applied", "responded", "interview", "rejected", "offer", "closed")
ARTIFACTS = ("meta.json", "resume.json", "resume.pdf", "resume.tagged.md",
             "cover_letter.pdf", "cover_letter.md", "cover_letter.tagged.md", "cover_letter.json",
             "answers.md", "answers.tagged.md")


def _stop(conn, job_id: str, status: str, reason: str, d: Path | None = None) -> dict:
    core.set_draft_status(conn, job_id, status)
    core.log_decision("packet", job_id, f"stopped:{status}", reason)
    result = {"job_id": job_id, "status": status, "reason": reason}
    if d is not None:
        result["dir"] = str(d)
    return result


def _inputs(job, requested: Path, skip_review: bool, offline: bool, skip_panel: bool,
            force: bool = False) -> str:
    """Invalidate checkpoints when evidence, instructions, code or options change."""
    paths = [core.DATA / n for n in ("profile.yaml", "answers_bank.yaml", "master_resume.yaml",
                                     "approved_bullets.yaml")]
    paths += [core.PRIVATE / "models.yaml", core.ROOT / 'models.example.yaml', requested]
    for folder in (core.TEMPLATES, core.SKILLS, core.PRINCIPLES):
        paths += sorted(p for p in folder.rglob("*") if p.is_file())
    for folder in (core.ROOT / "agents", core.ROOT / "checks"):
        paths += sorted(folder.rglob("*.py"))
    paths += [core.ROOT / "schema.sql", core.ROOT / "requirements.txt"]
    payload = {
        "checkpoint_version": 1,
        "job": {k: job[k] for k in ("id", "company", "title", "location", "req_id", "url",
                                   "raw_text", "parsed_json")},
        "files": [(str(p), core.sha256_file(p) if p.exists() else None) for p in paths],
        "options": [skip_review, offline, skip_panel] + ([True] if force else []),
    }
    return hashlib.sha256(core.dumps(payload).encode()).hexdigest()


def _manifest(d: Path) -> dict:
    return {n: core.sha256_file(d / n) for n in ARTIFACTS if (d / n).exists()}


def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(core.dumps(state))
    temp.replace(path)


def build(job_id: str, skip_review: bool = False, offline: bool = False,
          skip_panel: bool = False, force: bool = False) -> dict:
    """force=True builds a packet for a posting the fit agent scored as `skip`: you
    handed over the posting, so you decide. A `blocked` posting (a quoted restriction
    you do not meet) is never forced."""
    conn = core.connect()
    try:
        return _build(conn, job_id, skip_review, offline, skip_panel, force)
    finally:
        conn.close()


def _build(conn, job_id: str, skip_review: bool, offline: bool, skip_panel: bool,
           force: bool = False) -> dict:
    job = core.get_job(conn, job_id)
    if core.manually_skipped(conn, job_id):
        return {'job_id': job_id, 'status': 'skipped', 'reason': 'manually skipped; unskip before drafting'}
    floor = core.min_salary(core.load_profile())
    recorded = not discover.may_reopen(conn, job_id)
    automatic_closure = job['status'] == 'closed' and not recorded
    if recorded or (job['status'] in RECORDED_STATUSES and not automatic_closure):
        raise core.JobbotError(f"Job {job_id} is already {job['status']}; its application history is retained")
    if not offline and job["url"] and discover.parse_ats_url(job["url"]):
        try:
            live = discover.fetch_by_url(job["url"])
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as e:
            raise core.JobbotError(f"Live posting verification failed ({type(e).__name__}); retry later") from e
        if live is None:
            discover.close_posting(conn, job_id, "posting is no longer live")
            return {"job_id": job_id, "status": "closed", "reason": "posting is no longer live"}
        if job["req_id"] and live["req_id"] != job["req_id"]:
            # A mismatch needs corrected metadata, not a permanent closure.
            return _stop(conn, job_id, "needs_input", "live posting ID differs; re-import the correct posting")
        discover.refresh_posting(conn, job, live, min_pay=floor)
        job = core.get_job(conn, job_id)
    else:
        if not job['active'] or automatic_closure:
            return _stop(conn, job_id, 'closed', 'posting is inactive; rediscover it or recheck its live URL')
        core.log_decision("packet", job_id, "unverified_source",
                          "offline mode or no supported ATS URL; live verification skipped")

    if exclusion := core.salary_exclusion(job['comp_max'], floor):
        return _stop(conn, job_id, 'below_salary_floor', exclusion)

    fit = conn.execute("SELECT decision FROM fit WHERE job_id=?", (job_id,)).fetchone()
    if fit is None:
        from . import fit as fit_agent
        result = fit_agent.score_job(conn, job_id)
        decision = result["decision"]
        if decision == 'stale':
            raise core.JobbotError('The job changed during scoring; no packet was written')
        job = core.get_job(conn, job_id)
    else:
        decision = fit["decision"]
    if decision != "shortlist":
        if force and decision != "blocked":
            core.log_decision("packet", job_id, "forced",
                              f"fit decision is {decision}; the candidate asked for a packet anyway")
        else:
            status = "blocked" if decision == "blocked" else "skipped"
            return _stop(conn, job_id, status, f"fit decision is {decision}"
                         + ("" if decision == "blocked" else "; re-run with --force to build it anyway"))

    d = core.job_dir(job_id, conn)
    requested = d / "requested_changes.md"
    key = _inputs(job, requested, skip_review, offline, skip_panel, force)
    state_path = d / "packet_state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if state.get("inputs") != key or state.get("manifest", {}) != _manifest(d):
        state = {"inputs": key, "phase": "draft", "fix_loops": 0, "panel_round": 0,
                 "blocking": [], "feedback": []}
    if state["phase"] == "complete":
        result = state["result"]
        if result['status'] == 'ready_for_review':
            from .tracker import missing_packet_files

            draft_missing, archive_missing = missing_packet_files(conn, job_id, d)
            if not draft_missing and archive_missing:
                # The checkpoint matched the current bytes. Repair their archive without redrafting.
                _record_documents(conn, job_id, d, 'passed')
        return result

    while True:
        if state["phase"] == "draft":
            version = _next_version(job_id, conn)
            d = tailor.build(conn, job_id, state["feedback"] or None, version)
            # Reports from previous bytes must not appear to review the new draft.
            stale = ["review.md", "checks.json", "ats.json"]
            if not state["panel_round"]:
                stale += ["panel.json", "panel.md"]
            for name in stale:
                (d / name).unlink(missing_ok=True)
            state.update(phase="checks", manifest=_manifest(d))
            core.set_draft_status(conn, job_id, "packet_drafted")
            _save(state_path, state)

        if state["phase"] == "checks":
            results = run_all.run(d, offline=offline)
            state.update(checks=results, blocking=run_all.failures(results), blocking_source="checks", phase="review")
            _save(state_path, state)

        if state["phase"] == "review":
            if not state["blocking"] and not skip_review:
                state["blocking"] = review.act_on(review.review(conn, job_id, d, state["checks"]))
                state["blocking_source"] = "review"
                core.set_draft_status(conn, job_id, "reviewed")
            state["phase"] = "decide"
            _save(state_path, state)

        if state["phase"] == "decide":
            if state["blocking"]:
                if state["fix_loops"] >= MAX_FIX_LOOPS:
                    break
                state.update(fix_loops=state["fix_loops"] + 1,
                             feedback=[{"source": state["blocking_source"], "text": f}
                                       for f in state["blocking"]], phase="draft")
                _save(state_path, state)
                continue
            if skip_review or skip_panel or state["panel_round"]:
                break
            state.update(panel_round=state["panel_round"] + 1, phase="panel")
            _save(state_path, state)

        if state["phase"] == "panel":
            try:
                verdict = panel.run(conn, job_id, d, state["panel_round"])
            except core.ManualTaskPending:
                raise
            except core.JobbotError as exc:
                core.log_decision('panel', job_id, 'advisory_unavailable', str(exc))
                core.warn(f"advisory critique unavailable: {exc}")
                break
            # At most one advisory edit. Only code checks and the accuracy
            # review judge its result, not an editorial score or prediction.
            if verdict['done'] or not verdict['revisions']:
                break
            state.update(feedback=[{"source": "panel", "text": r} for r in verdict['revisions']], phase="draft")
            _save(state_path, state)

    blocking = state['blocking']
    unanswered = core.unanswered_questions(d)
    _record_documents(conn, job_id, d, 'changes_requested' if blocking else 'needs_input' if unanswered else 'passed')
    if blocking:
        (d / 'open_issues.md').write_text(
            '# Unresolved packet issues\n\n' + '\n'.join(f'- {f}' for f in blocking) + '\n')
        result = _stop(conn, job_id, 'needs_input', 'Unresolved review issues; see open_issues.md', d)
    else:
        (d / 'open_issues.md').unlink(missing_ok=True)
        requested.unlink(missing_ok=True)
        status = 'needs_input' if unanswered else 'ready_for_review'
        core.set_draft_status(conn, job_id, status)
        core.log_decision('packet', job_id, status, f'checks passed; review_mode: {review.mode(skip_review)}; '
                          f'panel skipped={skip_panel or skip_review}; live verification skipped={offline}; '
                          f'unanswered questions={unanswered}')
        result = {'job_id': job_id, 'status': status, 'dir': str(d)}
        if unanswered:
            result['reason'] = 'Draft checks passed; candidate answers still needed'
    result.update(need_input=bool(blocking or unanswered), unanswered=unanswered, review_mode=review.mode(skip_review))
    state.update(phase="complete", result=result, manifest=_manifest(d),
                 inputs=_inputs(job, requested, skip_review, offline, skip_panel, force))
    _save(state_path, state)
    return result


def _next_version(job_id: str, conn) -> int:
    meta = core.job_dir(job_id, conn) / "meta.json"
    return json.loads(meta.read_text())["version"] + 1 if meta.exists() else 1


def _record_documents(conn, job_id: str, d: Path, review_status: str) -> None:
    kinds = {"resume.pdf": "resume", "cover_letter.pdf": "cover_letter",
             "cover_letter.md": "cover_letter_source", "answers.md": "answers"}
    for name, kind in kinds.items():
        if (d / name).exists():
            tagged = d / 'resume.tagged.md'
            doc_id = core.record_document(conn, job_id, kind, d / name,
                                          tagged=tagged if kind == 'resume' and tagged.is_file() else None)
            conn.execute("UPDATE documents SET review_status=? WHERE id=?", (review_status, doc_id))
    conn.commit()
