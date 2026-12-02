"""Move personal files out of the code checkout into the private folder.

    python jobbot.py migrate-private [--dry-run]

Same relative layout (data/, out/, models.yaml, ...), so paths recorded in the tracker
keep working. Nothing is overwritten: identical copies are de-duplicated, different
ones stop the move. Plain software: no AI, no network.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import core
from .privacy import PRIVATE_PATHS

STAY = ('.streamlit/secrets.toml',)   # Streamlit reads it from the checkout


def _files(path: Path) -> list[Path]:
    return [path] if path.is_file() else sorted(p for p in path.rglob('*') if p.is_file() or p.is_symlink())


def plan(root: Path | None = None) -> list[tuple[Path, Path]]:
    """(source, destination) for every private file still inside the checkout."""
    root = root or core.ROOT
    if core.PRIVATE.resolve() == root.resolve():
        raise core.JobbotError('the private folder is the checkout itself; set JOBBOT_HOME or unset JOBBOT_ROOT')
    moves = []
    for name in PRIVATE_PATHS:
        if name in STAY or not (root / name).exists():
            continue
        for src in _files(root / name):
            moves.append((src, core.PRIVATE / src.relative_to(root)))
    return moves


def conflicts(moves: list[tuple[Path, Path]]) -> list[str]:
    return [core.display(dst) for src, dst in moves
            if dst.exists() and (src.is_symlink() or core.sha256_file(src) != core.sha256_file(dst))]


def run(dry_run: bool = False, root: Path | None = None) -> dict:
    root = root or core.ROOT
    moves = plan(root)
    clash = conflicts(moves)
    if clash:
        raise core.JobbotError('these already exist with different contents; nothing moved: '
                               + ', '.join(clash[:10]) + (' ...' if len(clash) > 10 else ''))
    seed = core.DATA / 'companies.yaml'
    if not dry_run:
        core.ensure_private()
        for src, dst in moves:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                src.unlink()                      # identical copy already private
            else:
                shutil.move(str(src), str(dst))
        if not seed.exists() and (core.REPO_DATA / 'companies.yaml').exists():
            shutil.copy(core.REPO_DATA / 'companies.yaml', seed)
        for name in PRIVATE_PATHS:                # drop the emptied folders
            folder = root / name
            if folder.is_dir():
                for d in sorted((p for p in folder.rglob('*') if p.is_dir()), reverse=True):
                    if not any(d.iterdir()):
                        d.rmdir()
                if not any(folder.iterdir()):
                    folder.rmdir()
        os.chmod(core.PRIVATE, 0o700)
    return {'moved': len(moves), 'to': core.PRIVATE, 'dry_run': dry_run}
