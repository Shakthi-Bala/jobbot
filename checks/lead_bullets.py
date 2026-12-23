"""Experience entries lead with their flagship result, and no bullet leads with a caveat.

preferences.resume_lead_facts maps an entry to the fact its first bullet must cite
({X001: F080}): when that entry is on the page, its headline result opens it instead of
setup work. Scope words such as "simulated" belong after the result, not before it.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from checks._lib import cli, core, diagnostic  # noqa: E402

ENTRY_RE = re.compile(r"^###\s.*\[([XP]\d{3})\]\s*$")
FACT_RE = re.compile(r"\[([FE]\d{3})\]")
CAVEAT_OPENER_RE = re.compile(
    r"^(?:\(|(?:simulated|supplied|although|though|despite|only|without|not|no|while|excluding|"
    r"limited\s+to|in\s+simulation|caveat|note)\b)", re.I)


def entries(tagged: str) -> dict[str, list[tuple[str, list[str]]]]:
    """{entry id: [(bullet text, fact ids), ...]} from resume.tagged.md."""
    out: dict[str, list[tuple[str, list[str]]]] = {}
    current: list[tuple[str, list[str]]] | None = None
    for line in tagged.splitlines():
        if line.startswith("## "):
            current = None
        m = ENTRY_RE.match(line)
        if m:
            current = out.setdefault(m.group(1), [])
        elif current is not None and line.startswith("- "):
            text = line[2:]
            current.append((FACT_RE.sub("", text).strip(), FACT_RE.findall(text)))
    return out


def check(d: Path, prefs: dict | None = None) -> list[str]:
    tagged = d / "resume.tagged.md"
    if not tagged.exists():
        return []
    if prefs is None:
        prefs = core.load_profile().get("preferences", {})
    found, bad = entries(tagged.read_text()), []
    for ref, fact in (prefs.get("resume_lead_facts") or {}).items():
        bullets = found.get(ref)
        if bullets and fact not in bullets[0][1]:
            bad.append(diagnostic(f"{ref} must open with its flagship result (a bullet citing {fact}), "
                                  "not setup or supporting work", location=ref,
                                  excerpt=bullets[0][0][:160]))
    for ref, bullets in found.items():
        for text, _ in bullets:
            m = CAVEAT_OPENER_RE.match(text)
            if m:
                bad.append(diagnostic("bullet leads with a caveat; state the result first and keep the "
                                      "scope words as a short trailing qualifier", location=ref,
                                      match=m.group(0), excerpt=text[:160]))
    return bad


if __name__ == "__main__":
    cli(check, "lead_bullets")
