"""Cheap pre-screen: rank the unscored backlog by titles and keywords, no AI.

Model calls are the expensive step. This ranks jobs still at `discovered` so
`fit --top N` spends them on the best matches first. It only orders work: it never
skips, blocks or changes a job's status.

Score (0-100):
  title      up to 40  closest target title (fuzzy), or a target keyword in the title
  keywords   up to 30  target keywords found in the posting
  skills     up to 20  profile skills found in the posting (strong > working > familiar)
  seniority  -25       posting asks for more years than targets.max_years_experience
"""
from __future__ import annotations

import json
import re

from rapidfuzz import fuzz

from . import core

SKILL_WEIGHT = {"strong": 3, "working": 2, "familiar": 1}
YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?years?(?:\s+of)?(?:\s+\w+){0,3}\s+experience", re.I)


def _has(term: str, text: str) -> bool:
    term = term.strip().lower()
    return bool(term) and re.search(rf"(?<![\w]){re.escape(term)}(?![\w])", text) is not None


def required_years(text: str) -> int | None:
    """Largest stated lower bound for 'N+ years ... experience' in the posting (the entry bar), if any."""
    found = [int(m.group(1)) for m in YEARS_RE.finditer(text or "")]
    found = [n for n in found if 0 < n <= 20]
    return max(found) if found else None


def score(job, profile: dict) -> dict:
    """{'score', 'reasons'} for one job row or dict."""
    targets = profile.get("targets", {}) or {}
    title = (job["title"] or "").lower()
    norm_title = core.normalize(title)
    text = f"{job['title']}\n{job['raw_text'] or ''}".lower()
    reasons = []

    best = max((fuzz.token_sort_ratio(core.normalize(t), norm_title)
                for t in targets.get("titles", []) or []), default=0)
    title_kw = [k for k in targets.get("include_keywords", []) or [] if _has(k, title)]
    title_pts = round(40 * max(best / 100 if best >= 60 else 0, 0.75 if title_kw else 0))
    if title_pts:
        reasons.append(f"title {round(best)}%" + (f" +{', '.join(title_kw)}" if title_kw else ""))

    try:
        parsed = json.loads(job["parsed_json"] or "{}")
    except (TypeError, ValueError):
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    kw_hits = [k for k in targets.get("include_keywords", []) or [] if _has(k, text)]
    kw_total = max(len(targets.get("include_keywords") or []), 1)
    kw_pts = round(30 * min(1.0, len(kw_hits) / min(kw_total, 4)))
    if kw_hits:
        reasons.append(f"keywords: {', '.join(kw_hits[:5])}")

    skills = [s for s in profile.get("skills", []) or [] if isinstance(s, dict) and s.get("skill")]
    possible = sum(SKILL_WEIGHT.get(str(s.get("level")), 1) for s in skills) or 1
    hit = [s for s in skills if _has(s["skill"], text)]
    got = sum(SKILL_WEIGHT.get(str(s.get("level")), 1) for s in hit)
    skill_pts = round(20 * min(1.0, got / max(possible * 0.5, 1)))
    if hit:
        reasons.append(f"skills: {', '.join(s['skill'] for s in hit[:5])}")

    penalty = 0
    def number(v):
        try:
            return int(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None
    max_years = number(targets.get("max_years_experience"))
    years = max(number(parsed.get("min_years_experience")) or 0, required_years(job["raw_text"] or "") or 0)
    if max_years is not None and years and years > max_years:
        penalty = 25
        reasons.append(f"asks {years}+ years")
    return {"score": max(0, min(100, title_pts + kw_pts + skill_pts - penalty)), "reasons": reasons}


def rank(conn=None, profile: dict | None = None, job_ids: list[str] | None = None) -> list[dict]:
    """The unscored backlog (or the given jobs), best match first; pay breaks ties."""
    conn = conn or core.connect()
    profile = profile or core.load_profile()
    if job_ids is None:
        from .fit import BACKLOG_SQL
        floor = core.min_salary(profile)
        rows = conn.execute(f'SELECT * FROM jobs j WHERE {BACKLOG_SQL}', (floor, floor)).fetchall()
    else:
        rows = [core.get_job(conn, jid) for jid in job_ids]
    ranked = [{"job_id": r["id"], "company": r["company"], "title": r["title"],
               "comp_max": r["comp_max"], **score(r, profile)} for r in rows]
    return sorted(ranked, key=lambda r: (-r["score"], r["comp_max"] is None, -(r["comp_max"] or 0)))
