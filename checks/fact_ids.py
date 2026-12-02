"""Every claim line has a valid [Fxxx]/[Exxx]/[Xxxx]/[Pxxx] or [A:key] tag."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from checks._lib import claim_lines, cli, core, diagnostic, tagged_files  # noqa: E402


def _resume_scope(d: Path, profile: dict) -> list[str]:
    path = d / 'resume.tagged.md'
    if not path.exists():
        return []
    sections = {name: {e['id']: e for e in profile.get(name, [])} for name in ('experience', 'projects')}
    section, entry = '', None
    bad = []
    tagged: dict[tuple[str, str], list[str]] = {}
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if line.startswith('## '):
            section, entry = line[3:].strip().casefold(), None
        elif section in sections and line.startswith('### '):
            matches = core.FACT_TAG_RE.findall(line)
            entry = sections[section].get(matches[-1]) if matches else None
            if not entry or entry.get('resume_exclude'):
                bad.append(f'{path.name}:{n} invalid or excluded {section} entry')
        elif section in sections and re.match(r'^\s*[-*] ', line):
            tags = set(core.FACT_TAG_RE.findall(line))
            if not entry or not tags or not tags <= set(entry.get('facts', [])):
                bad.append(f'{path.name}:{n} bullet cites facts outside its {section} entry')
            if entry:
                text = core.strip_tags(re.sub(r'^\s*[-*] ', '', line)).strip()
                tagged.setdefault((section, entry['id']), []).append(text)
    resume = d / 'resume.json'
    if resume.exists():
        data = json.loads(resume.read_text())
        for name in sections:
            for item in data.get(name, []):
                key = (name, item.get('ref_id'))
                if item.get('bullets') != tagged.pop(key, []):
                    bad.append(f'resume.json {name} bullets do not match tagged claims')
        if tagged:
            bad.append('resume.tagged.md contains bullets not present in resume.json')
    return bad


def check(d: Path) -> list[str]:
    profile = core.load_profile()
    ids = core.profile_ids(profile)
    bank = core.load_answers_bank()
    from agents.tailor import _bank_get
    bad = _resume_scope(d, profile)
    facts = {f["id"]: f for f in profile.get("facts", [])}
    for path in tagged_files(d):
        for n, line in claim_lines(path):
            if core.NEED_INPUT_RE.fullmatch(line):
                continue
            fact_tags = core.FACT_TAG_RE.findall(line)
            answer_tags = core.ANSWER_TAG_RE.findall(line)
            if not fact_tags and not answer_tags:
                bad.append(diagnostic(f"{path.name}:{n} uncited", claim=line[:120]))
            for t in fact_tags:
                if t not in ids:
                    bad.append(diagnostic(f"{path.name}:{n} unknown id {t}", claim=line[:120]))
                fact = facts.get(t, {})
                if fact.get('disclosure') == 'private':
                    bad.append(f'{path.name}:{n} cites non-disclosable fact {t}')
                caveats = fact.get('caveats') or []
                if not isinstance(caveats, list) or any(not isinstance(c, str) or not core.normalize(c) for c in caveats):
                    bad.append(f'{path.name}:{n} invalid caveats configuration for {t}')
                else:
                    claim = ' ' + core.normalize(core.strip_tags(line)) + ' '
                    if any(f' {core.normalize(c)} ' not in claim for c in caveats):
                        bad.append(f'{path.name}:{n} missing required caveat for {t}')
            for k in answer_tags:
                if _bank_get(bank, k) is None:
                    bad.append(f"{path.name}:{n} unknown answer key {k}")
    return bad


if __name__ == "__main__":
    cli(check, "fact_ids")
