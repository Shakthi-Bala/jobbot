"""Required letters and application questions cannot silently disappear from a packet."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from checks._lib import cli, core, db, diagnostic, meta  # noqa: E402


def resume_requirements(d: Path, prefs: dict, info: dict) -> list[str]:
    """Check resume structure independently of a live job or cover letter."""
    path = d / 'resume.json'
    resume = json.loads(path.read_text()) if path.exists() else {}
    projects = resume.get('projects', [])
    distinct = {p.get('ref_id') or p.get('heading') for p in projects
                if p.get('bullets') and (p.get('ref_id') or p.get('heading'))}
    v9 = info.get('resume_style') == 'v9'
    minimum = max(int(info.get('min_projects', 0)), int(prefs.get('resume_min_projects', 0)))
    minimum_bullets = max(int(info.get('min_project_bullets', 0)), int(prefs.get('resume_min_project_bullets', 0)))
    bad = []
    if v9:
        for key in ('education', 'experience', 'skills'):
            if not resume.get(key):
                bad.append(f'the V9 resume style requires {key}')
        if not str(resume.get('summary') or '').strip():
            bad.append('the V9 resume style requires a cited summary')
        if len(projects) != 4 or len(distinct) != 4:
            bad.append(f'the V9 resume style requires exactly 4 distinct projects; found {len(distinct)}')
    elif len(distinct) < minimum:
        bad.append(f'resume has {len(distinct)} distinct projects; candidate requires at least {minimum}')
    for project in projects:
        bullets = [b.strip() for b in project.get('bullets', []) if isinstance(b, str) and b.strip()]
        count = len(set(bullets))
        label = project.get('heading') or project.get('ref_id') or 'unnamed project'
        if v9 and (len(project.get('bullets', [])) != 2 or count != 2):
            bad.append(diagnostic('the V9 resume style requires exactly 2 distinct bullets per project', project=label))
        elif not v9 and count < minimum_bullets:
            bad.append(diagnostic(f'project has {count} distinct bullets; candidate requires at least {minimum_bullets}', project=label))
    return bad


def check(d: Path) -> list[str]:
    info = meta(d)
    job_id = info.get('job_id')
    job = db().execute('SELECT parsed_json, raw_text FROM jobs WHERE id=?', (job_id,)).fetchone()
    if job is None:
        return ['job missing from tracker']
    parsed = json.loads(job['parsed_json'] or '{}')
    profile = core.load_profile()
    prefs = profile.get('preferences', {})
    bad = resume_requirements(d, prefs, info)
    from agents.tailor import excluded, wants_cover_letter
    for pub in profile.get('publications', []) or []:
        if excluded(pub):
            continue
        planned = str(pub.get('planned_submission') or '')
        if pub.get('status') == 'in_preparation' and planned and planned < core.today():
            bad.append(diagnostic('publication planned_submission date has passed but its status is '
                                  'still in_preparation; confirm the real status in the profile',
                                  publication=pub.get('id'), planned_submission=planned))
    letter = d / 'cover_letter.md'
    if wants_cover_letter(parsed, {'preferences': prefs}) and (
            not letter.exists() or not letter.read_text().strip()):
        bad.append('a cover letter is required (posting request or preferences.cover_letter), '
                   'but the packet has none')
    if letter.exists() and info.get('company') and core.normalize(info['company']) not in core.normalize(
            letter.read_text()):
        bad.append(diagnostic('cover letter never names the company', company=info['company']))
    answers = d / 'answers.tagged.md'
    present = {core.normalize(line.removeprefix('## Q:').strip())
               for line in (answers.read_text().splitlines() if answers.exists() else [])
               if line.startswith('## Q:')}
    declared = {core.normalize(q) for q in parsed.get('application_questions', [])}
    for label in (answers.read_text().splitlines() if answers.exists() else []):
        if label.startswith('## Q:'):
            question = label.removeprefix('## Q:').strip()
            if core.normalize(question) not in declared or not core.quote_in_text(question, job['raw_text'] or ''):
                bad.append('unverified application question in packet:\n' + core.untrusted('application_question', question))
    for question in parsed.get('application_questions', []):
        if not core.quote_in_text(question, job['raw_text'] or ''):
            bad.append('application question is not quoted in the posting source:\n' + core.untrusted('application_question', question))
        if core.normalize(question) not in present:
            bad.append('required application question missing:\n' + core.untrusted('application_question', question))
    return bad


if __name__ == '__main__':
    cli(check, 'required_content')
