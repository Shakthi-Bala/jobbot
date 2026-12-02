"""Fit and eligibility agent: score 0-100, separate explicit restrictions from unknowns.

The model scores and finds evidence. Code decides what blocks: a restriction
counts only if its quote is verbatim in the posting, and whether it blocks you
is computed from profile.authorization, never from the model's opinion.
"""
from __future__ import annotations

import json
import re
import html
from contextlib import closing
from dataclasses import dataclass, field
from typing import Literal

from . import core
from .schemas import FitResult, FitRestriction


def _yes(v) -> bool:
    return v is True or str(v).lower() in ("yes", "true")


def _no(v) -> bool:
    return v is False or str(v).lower() in ("no", "false")


def restriction_effect(r: FitRestriction, auth: dict) -> str:
    """'blocks' | 'question' | 'ok'. 'unsure' is never a block (unknown-is-not-no)."""
    t = r.type
    if t == "sponsorship":
        # A sponsorship *mention* can describe support being available. Only a
        # clear negative statement is a blocking restriction; ambiguous text asks.
        denied = re.search(
            r"(?:\bno\b|\bnot\b|cannot|can't|unable|without|unavailable|ineligible)"
            r".{0,80}sponsor|sponsor.{0,80}(?:\bnot\b|unavailable|ineligible)",
            r.quote, re.I)
        if not denied:
            return "question"
        if _yes(auth.get("needs_sponsorship_now")):
            return "blocks"
        if _yes(auth.get("needs_sponsorship_future")):
            # "will not sponsor" postings block future sponsorship needs too
            return "blocks" if "future" in r.quote.lower() or "now or in the future" \
                in r.quote.lower() else "question"
        return "ok" if _no(auth.get("needs_sponsorship_now")) and \
            _no(auth.get("needs_sponsorship_future")) else "question"
    if t in ("citizenship", "export_control"):
        # Citizenship and export-control eligibility are separate user answers.
        key = "citizenship_eligible" if t == "citizenship" else "export_control_eligible"
        v = auth.get(key)
        return "blocks" if _no(v) else "ok" if _yes(v) else "question"
    if t == "clearance":
        v = auth.get("clearance_eligible")
        return "blocks" if _no(v) else "ok" if _yes(v) else "question"
    return "question"


def dealbreaker_hits(job, profile: dict) -> list[str]:
    db = profile.get("dealbreakers", {}) or {}
    text = core.normalize(f"{job['title']} {job['raw_text']}")
    hits = [f"excluded term: {t}" for t in db.get("excluded_terms", [])
            if core.normalize(t) and re.search(rf"(?<!\w){re.escape(core.normalize(t))}(?!\w)", text)]
    parsed = json.loads(job["parsed_json"] or "{}")
    allowed = [e.lower() for e in db.get("employment_types", [])]
    et = (parsed.get("employment_type") or "").lower()
    if allowed and et and not any(a in et for a in allowed):
        hits.append(f"employment type {et!r} not in {allowed}")
    return hits


def _not_scored(job, decision: Literal['skip', 'stale'], reason: str, score: int = 0) -> dict:
    return {'job_id': job['id'], 'score': score, 'decision': decision, 'blockers': [],
            'pay': core.pay_band(job['comp_max']), 'reason': reason}


def score_job(conn, job_id: str, profile: dict | None = None) -> dict:
    from . import discover
    profile = profile or core.load_profile()
    job = core.get_job(conn, job_id)
    if core.manually_skipped(conn, job_id):
        return _not_scored(job, 'skip', 'manually skipped; unskip before rescoring')
    if not job['active'] or job['status'] in discover.RECORDED or not discover.may_reopen(conn, job_id):
        return _not_scored(job, 'skip', 'posting is inactive or application history is recorded')
    floor = core.min_salary(profile)
    if exclusion := core.salary_exclusion(job['comp_max'], floor):
        return _not_scored(job, 'skip', exclusion)
    if job['parsed_json'] is None:  # manual mode: discovery queued the parse as a task
        parsed = discover.parse_posting(dict(job))
        outcome = discover.apply_parse(conn, job_id, job['raw_text'], parsed, job['raw_html'] or '',
                                       profile.get('targets', {}))
        if outcome != 'parsed':
            return _not_scored(job, outcome, 'posting changed during parsing' if outcome == 'stale'
                               else 'required experience exceeds the configured limit')
        job = core.get_job(conn, job_id)
        if exclusion := core.salary_exclusion(job['comp_max'], floor):
            return _not_scored(job, 'skip', exclusion)
        if not job['parsed_json'] or core.manually_skipped(conn, job_id):
            return _not_scored(job, 'stale', 'posting or decision changed during parsing')
    known_ids = core.profile_ids(profile)

    user = (
        "## Candidate profile (verified facts)\n" + core.dumps({
            k: profile.get(k) for k in
            ("authorization", "education", "experience", "projects", "skills", "facts",
             "targets", "dealbreakers")
        })
        + "\n\n" + core.untrusted("job_metadata", core.dumps({
            k: job[k] for k in ("company", "title", "location")}))
        + "\n" + core.untrusted("parsed_posting", job['parsed_json'] or '{}') + "\n"
        + core.untrusted("posting", job["raw_text"])
    )
    result = core.llm_json("fit", core.system_prompt("fit"), user, FitResult)

    # --- rules as code -------------------------------------------------
    restrictions, blockers = [], []
    parsed_restrictions = json.loads(job["parsed_json"] or "{}").get("restrictions", [])
    candidates = list(result.restrictions) + [FitRestriction(**r, note="From posting parse")
                                            for r in parsed_restrictions]
    seen = set()
    for r in candidates:
        r.quote = html.unescape(r.quote)
        key = (r.type, " ".join(r.quote.split()).casefold())
        if key in seen:
            continue
        seen.add(key)
        if not core.quote_in_text(r.quote, job["raw_text"]):
            core.log_decision("fit", job_id, "dropped_restriction",
                              f"quote not verbatim in posting: {r.quote[:120]}")
            continue
        effect = restriction_effect(r, profile.get("authorization", {}))
        restrictions.append({**r.model_dump(), "effect": effect})
        if effect == "blocks":
            blockers.append(f"{r.type}: \"{r.quote}\"")
        elif effect == "question":
            result.questions.append(f"Posting says \"{r.quote}\". Does this apply to you?")

    strengths = []
    for s in result.strengths:
        bad = [f for f in s.fact_ids if f not in known_ids]
        if bad or not s.fact_ids:
            core.log_decision("fit", job_id, "dropped_strength",
                              f"uncited or unknown ids {bad}: {s.text[:100]}")
            continue
        strengths.append(s.model_dump())

    score = max(0, min(100, result.score))
    deal = dealbreaker_hits(job, profile)
    threshold = profile.get("targets", {}).get("min_fit_score", 70)
    if blockers:
        decision, status = "blocked", "blocked"
    elif deal:
        decision, status = "skip", "skipped"
    elif score >= threshold:
        decision, status = "shortlist", "shortlisted"
    else:
        decision, status = "skip", "skipped"

    # Claim the original snapshot atomically. A concurrent user action, refresh,
    # closure or other scoring worker wins; do not overwrite it with stale output.
    updated = conn.execute(
        "UPDATE jobs AS j SET status=? WHERE id=? AND status=? AND active=1 "
        "AND raw_text IS ? AND parsed_json IS ? AND title IS ? AND company IS ? AND location IS ? AND comp_max IS ? "
        "AND status IN ('discovered','scored','shortlisted','skipped','blocked','below_salary_floor') "
        "AND NOT EXISTS (SELECT 1 FROM actions WHERE job_id=j.id AND action IN "
        f"('applied','responded','interview','rejected','offer','closed')) AND NOT {core.MANUAL_SKIP_SQL}",
        (status, job_id, job['status'], job['raw_text'], job['parsed_json'], job['title'],
         job['company'], job['location'], job['comp_max']))
    if not updated.rowcount:
        conn.commit()
        core.log_decision('fit', job_id, 'stale', 'job changed while scoring; result not stored')
        return _not_scored(job, 'stale', 'job changed while scoring; result not stored', score)
    conn.execute(
        "INSERT OR REPLACE INTO fit (job_id, score, strengths_json, gaps_json, restrictions_json, "
        "unknowns_json, questions_json, decision, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (job_id, score, core.dumps(strengths), core.dumps(result.gaps), core.dumps(restrictions),
         core.dumps(result.unknowns), core.dumps(result.questions), decision, core.now()),
    )
    conn.commit()
    from . import versions
    versions.assign(conn, job_id)
    reason = f"score {score} (threshold {threshold}); " + "; ".join(blockers + deal) \
        if blockers or deal else f"score {score} (threshold {threshold}). {result.summary}"
    core.log_decision("fit", job_id, decision, reason, [job["url"] or ""])
    return {"job_id": job_id, "score": score, "decision": decision, "blockers": blockers + deal,
            "pay": core.pay_band(job["comp_max"])}


@dataclass
class FitBatch:
    results: list[dict] = field(default_factory=list)
    scored: int = 0
    pending: int = 0
    stale: int = 0
    failed: int = 0
    skipped: int = 0

    @property
    def exit_code(self) -> int:
        if self.failed or self.stale:
            return 1
        return 3 if self.pending else 0

    def summary(self) -> str:
        return (f'Fit: {self.scored} scored, {self.pending} pending, {self.stale} stale, '
                f'{self.failed} failed, {self.skipped} not scored')


def run(job_ids: list[str] | None = None, top: int | None = None) -> FitBatch:
    """Score eligible jobs; manual tasks, stale results and provider errors are distinct."""
    with closing(core.connect()) as conn:
        profile = core.load_profile()
        if job_ids is None:
            job_ids = _backlog(conn, profile, top)
        batch = FitBatch()
        for jid in dict.fromkeys(job_ids):
            try:
                result = score_job(conn, jid, profile)
                if result['decision'] == 'stale':
                    batch.stale += 1
                elif result.get('reason'):
                    batch.skipped += 1
                else:
                    batch.scored += 1
                batch.results.append(result)
            except core.ManualTaskPending:
                batch.pending += 1
            except core.JobbotError as exc:
                batch.failed += 1
                core.warn(f"fit {jid}: {exc}")
                core.log_decision('fit', jid, 'error', str(exc))
            except Exception as exc:  # one malformed job must not stop the backlog
                batch.failed += 1
                core.warn(f"fit {jid}: unexpected {type(exc).__name__}: {exc}")
                core.log_decision('fit', jid, 'crash', type(exc).__name__)
        return batch


BACKLOG_SQL = ("j.status IN ('discovered','below_salary_floor') AND j.active=1 "
               f"AND NOT {core.MANUAL_SKIP_SQL} AND (? <= 0 OR j.comp_max IS NULL OR j.comp_max >= ?)")


def _backlog(conn, profile: dict, top: int | None) -> list[str]:
    if top is not None:
        from . import prescreen
        try:
            return [r['job_id'] for r in prescreen.rank(conn, profile)[:max(top, 0)]]
        except Exception as exc:  # the ranking is an optimization; fall back to pay order
            core.warn(f"pre-screen failed ({type(exc).__name__}); scoring by pay order")
    floor = core.min_salary(profile)
    return [r['id'] for r in conn.execute(
        f'SELECT j.id FROM jobs j WHERE {BACKLOG_SQL} ORDER BY {core.PAY_ORDER_SQL} LIMIT ?',
        (floor, floor, -1 if top is None else max(top, 0)))]
