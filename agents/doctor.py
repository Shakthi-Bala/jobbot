"""`python jobbot.py doctor`: one report on everything that commonly breaks a run.

Packages, PDF renderers, the private folder, the profile, publication deadlines,
git hooks, the tracker and pending tasks. Read-only and offline: it changes nothing
and prints no personal details beyond paths and IDs.
"""
from __future__ import annotations

import importlib.metadata as md
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from . import core

OK, WARN, FAIL = "ok", "warn", "FAIL"
OPTIONAL = {"google-api-python-client", "google-auth-oauthlib", "typst"}   # features degrade, runs continue
SOON_DAYS = 14


def _requirements(path: Path) -> list[Requirement]:
    reqs = []
    for line in path.read_text().splitlines() if path.exists() else []:
        line = line.split("#", 1)[0].strip()
        if line:
            req = Requirement(line)
            if req.marker is None or req.marker.evaluate():
                reqs.append(req)
    return reqs


def packages(root: Path | None = None) -> list[tuple[str, str, str]]:
    root = root or core.ROOT
    out = []
    for req in _requirements(root / "requirements.txt"):
        name = canonicalize_name(req.name)
        try:
            have = md.version(name)
        except md.PackageNotFoundError:
            level = WARN if name in OPTIONAL else FAIL
            out.append((level, "packages", f"{name} is not installed (pip install -r requirements.txt)"))
            continue
        if req.specifier and not req.specifier.contains(have, prereleases=True):
            out.append((FAIL, "packages", f"{name} {have} does not satisfy {req.specifier}"))
    lock = root / "requirements.lock"
    if sys.version_info[:2] == (3, 12) and lock.exists():
        pinned = dict(re.findall(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)", lock.read_text(), re.M))
        drift = []
        for name, want in pinned.items():
            try:
                have = md.version(name)
            except md.PackageNotFoundError:
                continue
            if have != want:
                drift.append(f"{name} {have} (lock {want})")
        if drift:
            out.append((WARN, "packages", f"{len(drift)} package(s) differ from requirements.lock: "
                        + ", ".join(drift[:5]) + ("…" if len(drift) > 5 else "")
                        + " (pip install -r requirements.lock)"))
    if sys.version_info < (3, 10):
        out.append((FAIL, "packages", f"Python {sys.version.split()[0]} is too old; use 3.10+"))
    return out or [(OK, "packages", "all required packages installed")]


def renderers() -> list[tuple[str, str, str]]:
    from . import latex
    out = []
    try:
        fmt = core.load_profile().get("preferences", {}).get("resume_format", "typst")
    except core.JobbotError:
        fmt = "typst"
    has_typst = bool(shutil.which("typst"))
    if not has_typst:
        try:
            import typst  # noqa: F401
            has_typst = True
        except ImportError:
            pass
    engine = latex.engine()
    if fmt == "latex" and not engine:
        out.append((WARN if has_typst else FAIL, "pdf",
                    "resume_format is latex but no LaTeX engine (tectonic, latexmk, pdflatex, xelatex) "
                    "is installed; PDFs fall back to the Typst layout"))
    if not has_typst:
        out.append((FAIL if fmt == "typst" or not engine else WARN, "pdf",
                    "no Typst renderer: install the `typst` CLI or `pip install typst`"))
    if not shutil.which("pdftotext"):
        try:
            import pypdf  # noqa: F401
        except ImportError:
            out.append((WARN, "pdf", "no PDF text extractor (pdftotext or pypdf); the ATS check cannot read PDFs"))
    return out or [(OK, "pdf", f"{fmt} rendering available" + (f" ({Path(engine).name})" if engine else ""))]


def private_folder() -> list[tuple[str, str, str]]:
    from . import privacy
    out = [(FAIL, "private", p) for p in privacy.layout_problems()]
    if not core.PRIVATE.exists():
        return out + [(FAIL, "private", f"{core.PRIVATE} does not exist; run `python jobbot.py init`")]
    if core.PRIVATE != core.ROOT:
        mode = stat.S_IMODE(core.PRIVATE.stat().st_mode)
        if mode & 0o077:
            out.append((FAIL, "private", f"{core.PRIVATE} is mode {mode:o}; others can read it "
                                         f"(chmod 700 {core.PRIVATE})"))
    for name in ("profile.yaml", "answers_bank.yaml"):
        if not (core.DATA / name).exists():
            out.append((FAIL if name == "profile.yaml" else WARN, "private",
                        f"data/{name} is missing (python jobbot.py init creates it from the example)"))
    return out or [(OK, "private", f"{core.PRIVATE} exists, mode 700, outside git")]


def _ref_ids(profile: dict) -> list[tuple[str, str]]:
    """(owner, referenced fact ID) pairs from entries and skills."""
    refs = []
    for key in ("education", "experience", "projects"):
        for e in profile.get(key) or []:
            refs += [(e.get("id", key), f) for f in e.get("facts") or []]
    for s in profile.get("skills") or []:
        if isinstance(s, dict):
            refs += [(f"skill {s.get('skill')}", f) for f in s.get("evidence") or []]
    return refs


def profile_report(today: date | None = None) -> list[tuple[str, str, str]]:
    from . import tailor
    today = today or date.fromisoformat(core.today())
    try:
        profile = core.load_profile()
    except core.JobbotError as e:
        return [(FAIL, "profile", str(e))]
    except Exception as e:  # malformed YAML
        return [(FAIL, "profile", f"profile.yaml cannot be read: {type(e).__name__}: {str(e)[:200]}")]
    out = []
    facts = [f.get("id") for f in profile.get("facts") or [] if isinstance(f, dict)]
    dupes = sorted({str(f) for f in facts if f and facts.count(f) > 1})
    if dupes:
        out.append((FAIL, "profile", f"duplicate fact IDs: {', '.join(dupes)}"))
    if any(not f for f in facts):
        out.append((FAIL, "profile", "a fact has no id"))
    known = core.profile_ids(profile)
    missing = sorted({f"{owner} -> {ref}" for owner, ref in _ref_ids(profile) if ref not in known})
    if missing:
        out.append((FAIL, "profile", f"{len(missing)} reference(s) to unknown fact IDs: "
                    + ", ".join(missing[:6]) + ("…" if len(missing) > 6 else "")))
    for key in ("titles", "locations"):
        if not profile.get("targets", {}).get(key):
            out.append((WARN, "profile", f"targets.{key} is empty; discovery will match broadly"))
    try:
        tailor.publications(profile)
        tailor.awards(profile)
        if profile['preferences'].get('resume_style') == 'v9':
            from . import latex
            if not latex.engine():
                out.append((FAIL, 'resume_style', 'the V9 resume style requires Tectonic or TeX Live'))
            if not tailor.base_skill_groups(profile):
                out.append((FAIL, 'resume_style', 'the V9 resume style requires verified resume_skill_groups'))
    except core.JobbotError as e:
        out.append((FAIL, "profile", str(e)))
    for pub in profile.get("publications") or []:
        if tailor.excluded(pub):
            continue
        planned = str(pub.get("planned_submission") or "")
        if pub.get("status") != "in_preparation" or not planned:
            continue
        try:
            due = date.fromisoformat(planned[:10])
        except ValueError:
            out.append((FAIL, "deadlines", f"publication {pub.get('id')}: planned_submission {planned!r} "
                                           "is not YYYY-MM-DD"))
            continue
        if due < today:
            out.append((FAIL, "deadlines", f"publication {pub.get('id')}: planned_submission {planned} has "
                                           "passed but status is still in_preparation; every packet's "
                                           "required_content check fails until you update it"))
        elif due <= today + timedelta(days=SOON_DAYS):
            out.append((WARN, "deadlines", f"publication {pub.get('id')}: planned_submission {planned} is in "
                                           f"{(due - today).days} day(s); change status once submitted"))
    return out or [(OK, "profile", f"profile valid ({len(facts)} facts, all references resolve)")]


def hooks(root: Path | None = None) -> list[tuple[str, str, str]]:
    from . import privacy
    root = root or core.ROOT
    try:
        hook_dir = root / subprocess.run(["git", "rev-parse", "--git-path", "hooks"], cwd=root,
                                         capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return [(WARN, "hooks", "not a git checkout; privacy hooks not applicable")]
    out = []
    for name in privacy.HOOKS:
        hook = hook_dir / name
        if not hook.exists() or "jobbot.py privacy" not in hook.read_text(errors="replace"):
            out.append((FAIL, "hooks", f"{name} privacy hook missing (python jobbot.py privacy --install-hook)"))
        elif not os.access(hook, os.X_OK):
            out.append((FAIL, "hooks", f"{name} hook is not executable (chmod +x {hook})"))
        else:
            if name == "pre-push" and "--remote" not in hook.read_text(errors="replace"):
                out.append((WARN, "hooks", "pre-push hook is outdated: pushing a new branch or tag rescans "
                                           "published history; re-run python jobbot.py privacy --install-hook"))
            m = re.search(r"(\S+python[\w.]*)\s+jobbot\.py", hook.read_text())
            exe = m.group(1).strip("'\"") if m else ""
            if exe and exe.startswith("/") and not Path(exe).exists():
                out.append((FAIL, "hooks", f"{name} hook runs {exe}, which no longer exists; re-run "
                                           "python jobbot.py privacy --install-hook"))
    return out or [(OK, "hooks", "pre-commit and pre-push privacy hooks installed")]


def tracker() -> list[tuple[str, str, str]]:
    from .tracker import missing_packet_files

    if not core.DB_PATH.exists():
        return [(WARN, "tracker", "no tracker yet (python jobbot.py init)")]
    try:
        conn = sqlite3.connect(core.DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        result = conn.execute("PRAGMA quick_check").fetchone()[0]
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
        missing_drafts = missing_archives = 0
        for (job_id,) in conn.execute("SELECT id FROM jobs WHERE status='ready_for_review'"):
            draft = core.job_dir(job_id, conn, create=False)
            draft_missing, archive_missing = missing_packet_files(conn, job_id, draft)
            missing_drafts += draft_missing
            missing_archives += archive_missing
        conn.close()
    except sqlite3.Error as e:
        return [(FAIL, "tracker", f"tracker.db cannot be read: {e}")]
    if result != "ok":
        return [(FAIL, "tracker", f"tracker.db integrity check: {result}")]
    out = [(OK, "tracker", f"{sum(counts.values())} job(s); {counts.get('discovered', 0)} not scored yet")]
    if missing_drafts or missing_archives:
        out.append((WARN, "packets", f"{missing_drafts} ready-for-review job(s) lack current packet files; "
                    f"{missing_archives} lack their latest archived resume. Restore from backup or rebuild; "
                    "do not record an application against missing bytes."))
    pending = core.pending_tasks()
    if pending:
        out.append((WARN, "tasks", f"{len(pending)} manual-mode task(s) waiting in {core.tasks_dir()}"))
    return out


def models() -> list[tuple[str, str, str]]:
    try:
        manual = core.is_manual()
    except core.JobbotError as e:
        return [(FAIL, "models", str(e))]
    if manual:
        return [(OK, "models", "manual mode: no API key needed")]
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))   # the SDK reads only the environment
    return [(OK if has_key else FAIL, "models",
             "API mode, key configured" if has_key else
             "API mode but ANTHROPIC_API_KEY is not set (or set `mode: manual` in models.yaml)")]


STRAY_NAMES = {"tracker.db", "approved_bullets.yaml", "answers_bank.yaml", "master_resume.yaml",
               "decisions.tsv", "applications.edits.json"}
STRAY_PLACES = ("Downloads", "Desktop", "Documents")


def stray_copies(home: Path | None = None, depth: int = 3) -> list[tuple[str, str, str]]:
    """Old copies of private data outside the protected folder (e.g. an unzipped export)."""
    home = home or Path.home()
    skip = {core.PRIVATE.resolve(), core.ROOT.resolve()}
    found: set[Path] = set()
    for place in STRAY_PLACES:
        base = home / place
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            here = Path(dirpath)
            if here.resolve() in skip or len(here.relative_to(base).parts) >= depth:
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", ".venv")]
            if STRAY_NAMES & set(filenames):
                found.add(here)
    return [(WARN, "privacy", f"private-looking jobbot files outside {core.PRIVATE}: {p} "
                              "(move what you need into the private folder, then delete it)")
            for p in sorted(found)] or [(OK, "privacy", "no stray copies of private data in "
                                                       + ", ".join(f"~/{p}" for p in STRAY_PLACES))]


def backups() -> list[tuple[str, str, str]]:
    from . import backup
    out = []
    folder = backup.default_dir()
    plain = backup.plaintext_copies(folder)
    if plain:
        out.append((WARN, "backup", f"{len(plain)} unencrypted file(s) in {folder} (e.g. {plain[0].name}); "
                                    "make an encrypted backup (python jobbot.py backup) and delete them"))
    last = backup.latest(folder)
    if last is None:
        out.append((WARN, "backup", f"no encrypted backup in {folder}; run: python jobbot.py backup"))
    else:
        import time
        age = (time.time() - last.stat().st_mtime) / 86400
        if age > 30:
            out.append((WARN, "backup", f"latest encrypted backup is {age:.0f} days old ({last.name})"))
    return out if out or last is None else [(OK, "backup", f"encrypted backup {last.name}")]


CHECKS = (packages, renderers, private_folder, profile_report, hooks, tracker, models, backups, stray_copies)


def run() -> list[tuple[str, str, str]]:
    results = []
    for check in CHECKS:
        try:
            results += check()
        except Exception as e:  # a broken check must not hide the others
            results.append((FAIL, check.__name__, f"check crashed: {type(e).__name__}: {str(e)[:200]}"))
    return results
