"""Enforce configured literal disclosure restrictions on outgoing document text."""
from pathlib import Path

from checks._lib import core, pdf_text, rendered_texts, tagged_files


def check(d: Path) -> list[str]:
    prefs = core.load_profile().get('preferences', {})
    rules = prefs.get('resume_disclosure_forbidden_phrases') or []
    if not isinstance(rules, list) or any(not isinstance(rule, str) or not core.normalize(rule) for rule in rules):
        return ['resume_disclosure_forbidden_phrases must be a list of nonempty phrases']
    if not rules:
        return []
    texts = rendered_texts(d)
    texts.update({str(p.relative_to(d)): p.read_text() for p in tagged_files(d)})
    texts.update({p.name: pdf_text(p) for p in (d / 'resume.pdf', d / 'cover_letter.pdf') if p.exists()})
    return [f'{name}: violates disclosure phrase rule {i}' for name, text in texts.items()
            for i, rule in enumerate(rules, 1)
            if f' {core.normalize(rule)} ' in f' {core.normalize(text)} ']
