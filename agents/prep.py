"""Interview prep packet: likely questions, STAR stories, gaps and questions to ask.

    python jobbot.py prep JOB_ID [--force]

Runs once you record an interview (`outcome JOB_ID interview`); --force prepares earlier.
Inputs are the posting, the résumé you actually sent and your verified facts. Rules as
code: unknown fact IDs are removed, stories without evidence are dropped, answers and gap
replies without evidence are flagged in the packet, and non-verbatim posting quotes are
cleared. Writes out/<job>/interview_prep.md.
"""
from __future__ import annotations

import sys
from pathlib import Path

from . import core
from .schemas import InterviewPrep


def sent_resume(conn, job_id: str) -> str:
    """Text of the résumé recorded at mark-applied, else the packet's current draft."""
    row = conn.execute("SELECT d.path, d.sha256 FROM actions a LEFT JOIN documents d ON d.id=a.doc_id "
                       "WHERE a.job_id=? AND a.action='applied' ORDER BY a.id LIMIT 1", (job_id,)).fetchone()
    if row:
        if not row['path']:
            return ''
        path = core.private_path(row['path'])
        if not path.is_file() or core.sha256_file(path) != row['sha256']:
            core.warn(f'{job_id}: submitted résumé is missing or changed; not using the current draft')
            return ''
        if path.suffix.lower() == '.pdf':
            sys.path.insert(0, str(core.ROOT))
            from checks._lib import pdf_text
            return pdf_text(path)
        return ''
    draft = core.job_dir(job_id, conn, create=False) / 'resume.tagged.md'
    return draft.read_text() if draft.exists() else ''


def build(conn, job_id: str, force: bool = False) -> InterviewPrep:
    job = core.get_job(conn, job_id)
    interviewing = conn.execute("SELECT 1 FROM actions WHERE job_id=? AND action IN ('interview','offer')",
                                (job_id,)).fetchone()
    if not (interviewing or force):
        raise core.JobbotError(f"{job_id} has no interview recorded; run `python jobbot.py outcome {job_id} "
                               "interview` first, or pass --force")
    profile = core.load_profile()
    fit = conn.execute("SELECT strengths_json, gaps_json FROM fit WHERE job_id=?", (job_id,)).fetchone()
    user = (
        "## Candidate profile (the ONLY source of facts about the candidate)\n" + core.dumps({
            k: profile.get(k) for k in ("education", "experience", "projects", "skills", "facts",
                                        "publications")})
        + "\n\n" + core.untrusted("job_metadata", core.dumps({k: job[k] for k in ("company", "title", "location")}))
        + "\n" + core.untrusted("parsed_posting", job["parsed_json"] or "{}")
        + "\n" + core.untrusted("posting", job["raw_text"] or "")
        + "\n" + core.untrusted("sent_resume", sent_resume(conn, job_id) or "(no résumé on file)")
        + ("\n" + core.untrusted("fit_analysis", f"strengths: {fit['strengths_json']}\ngaps: {fit['gaps_json']}")
           if fit else ""))
    result = core.llm_json("writing", core.system_prompt("interview-prep"), user, InterviewPrep)
    return enforce(result, profile, job, job_id)


def enforce(prep: InterviewPrep, profile: dict, job, job_id: str) -> InterviewPrep:
    known = core.profile_ids(profile)
    posting = job["raw_text"] or ""

    def clean_ids(item):
        bad = [f for f in item.fact_ids if f not in known]
        if bad:
            core.log_decision("prep", job_id, "dropped_ids", f"unknown fact IDs {bad}")
        item.fact_ids = [f for f in item.fact_ids if f in known]

    def clean_quote(item):
        if item.posting_quote and not core.quote_in_text(item.posting_quote, posting):
            core.log_decision("prep", job_id, "dropped_quote", item.posting_quote[:120])
            item.posting_quote = ""

    for q in prep.likely_questions:
        clean_ids(q)
        clean_quote(q)
    for t in prep.technical_topics:
        clean_quote(t)
    for item in prep.stories + prep.gaps:
        clean_ids(item)
    dropped = [s.title for s in prep.stories if not s.fact_ids]
    if dropped:
        core.log_decision("prep", job_id, "dropped_stories", f"no evidence: {dropped}")
    prep.stories = [s for s in prep.stories if s.fact_ids]
    return prep


def write(conn, job, prep: InterviewPrep) -> Path:
    d = core.job_dir(job["id"], conn)
    (d / "interview_prep.json").write_text(core.dumps(prep.model_dump()))
    cite = lambda ids: f" [{', '.join(ids)}]" if ids else " *(no cited evidence: check before you say it)*"
    lines = [f"# Interview prep: {job['title']} at {job['company']}", "", prep.summary, "",
             "Claims about you cite profile facts in [brackets]; anything marked as uncited has no "
             "evidence on file. Check each one before you say it.", "",
             "## Likely questions", ""]
    for i, q in enumerate(prep.likely_questions, 1):
        lines.append(f"### {i}. {q.question}{cite(q.fact_ids)}")
        if q.posting_quote:
            lines.append(f"> Posting: \"{q.posting_quote}\"")
        lines += [f"- {p}" for p in q.answer_outline] + [""]
    lines += ["## Stories (STAR)", ""]
    for s in prep.stories:
        lines += [f"### {s.title}{cite(s.fact_ids)}", f"- **Situation:** {s.situation}", f"- **Task:** {s.task}",
                  f"- **Action:** {s.action}", f"- **Result:** {s.result}"]
        if s.use_for:
            lines.append(f"- *Use for:* {', '.join(s.use_for)}")
        lines.append("")
    if prep.gaps:
        lines += ["## Gaps and honest answers", ""]
        lines += [f"- **{g.gap}:** {g.honest_answer}{cite(g.fact_ids)}" for g in prep.gaps] + [""]
    if prep.technical_topics:
        lines += ["## Technical refresh", ""]
        for t in prep.technical_topics:
            lines.append(f"- **{t.topic}**" + (f" (\"{t.posting_quote}\")" if t.posting_quote else "")
                         + (": " + "; ".join(t.review) if t.review else ""))
        lines.append("")
    lines += ["## Questions to ask", ""] + [f"- {q}" for q in prep.questions_to_ask] + [""]
    if prep.verify_before:
        lines += ["## Check before the interview", ""] + [f"- [ ] {v}" for v in prep.verify_before] + [""]
    path = d / "interview_prep.md"
    path.write_text("\n".join(lines))
    core.log_decision("prep", job["id"], "written", core.display(path))
    return path


def run(job_id: str, force: bool = False) -> Path:
    conn = core.connect()
    job = core.get_job(conn, job_id)
    return write(conn, job, build(conn, job_id, force))
