"""No placeholder or still-running evaluation is printed as a result.

A reviewer reads "testing range estimates up to 10 m" as an unfinished result, and a
copied template such as "[X m] mean error" is worse. Pending work belongs in the
packet rationale as a missing measurement; the page leads with what is complete.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from checks._lib import cli, diagnostic  # noqa: E402

TAG_RE = re.compile(r"\s*\[(?:[A-Z]\d{3}|A:[^\]]+)\]")
PLACEHOLDER_RE = re.compile(
    r"\[[^\]\n]{0,20}\b(?:X|Y|Z|N|TBD|TODO)\b[^\]\n]{0,20}\]"   # [X m], [N trials], [TBD]
    r"|\b(?:TBD|TODO|TKTK)\b|\bXX+\b|\?\?")
PENDING_RE = re.compile(
    r"\b(?:currently|still|now)\s+(?:testing|evaluating|measuring|validating|benchmarking|tuning)\b"
    # a gerund clause that starts the bullet or follows ';' / ':' reads as a running test
    r"|(?:^|[;:]\s*)(?:testing|evaluating|validating|benchmarking|measuring)\s+(?!and\b)\w+"
    r"|\b(?:is|are)\s+(?:(?:currently|still|being)\s+)+(?:tested|evaluated|validated|measured|benchmarked)\b"
    r"|\b(?:results?|evaluations?|tests?|testing|validation|measurements?)\s+"
    r"(?:are\s+|is\s+)?(?:pending|in\s+progress|ongoing|underway|forthcoming)\b"
    r"|\bto\s+be\s+(?:measured|evaluated|determined|reported|validated)\b",
    re.I)


def _claims(d: Path) -> list[tuple[str, str]]:
    """(location, text) for every resume bullet, the summary and letter paragraphs."""
    out = []
    path = d / "resume.json"
    if path.exists():
        resume = json.loads(path.read_text())
        if resume.get("summary"):
            out.append(("resume summary", resume["summary"]))
        for section in ("experience", "projects"):
            for entry in resume.get(section, []):
                label = entry.get("heading") or entry.get("ref_id") or section
                out += [(f"resume: {label}", b) for b in entry.get("bullets", []) if isinstance(b, str)]
    elif (d / "resume.tagged.md").exists():  # batch folders keep only the tagged resume
        label = "resume"
        for line in (d / "resume.tagged.md").read_text().splitlines():
            if line.startswith("### "):
                label = "resume: " + TAG_RE.sub("", line[4:]).strip()
            elif line.startswith("- "):
                out.append((label, TAG_RE.sub("", line[2:]).strip()))
    letter = d / "cover_letter.md"
    if letter.exists():
        out += [("cover letter", p) for p in letter.read_text().split("\n\n") if p.strip()]
    return out


def check(d: Path) -> list[str]:
    bad = []
    for where, text in _claims(d):
        for pattern, message in (
                (PLACEHOLDER_RE, "placeholder printed in place of a measurement; use a verified "
                                 "number from the profile or remove the claim"),
                (PENDING_RE, "in-progress evaluation printed as a result; lead with completed "
                             "work and record the missing measurement in rationale")):
            m = pattern.search(text)
            if m:
                bad.append(diagnostic(message, location=where, match=m.group(0).strip(),
                                      excerpt=text[:160]))
    return bad


if __name__ == "__main__":
    cli(check, "pending_results")
