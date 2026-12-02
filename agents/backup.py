"""Encrypted backups of the private folder. The plaintext never touches the disk.

    python jobbot.py backup                         gpg passphrase (asked by gpg's pinentry)
    python jobbot.py backup --recipient KEY         gpg public key, or an age1... recipient
    python jobbot.py backup --passphrase-file F     unattended gpg (F must be mode 600)
    python jobbot.py backup --to DIR                default ~/backup/jobbot (JOBBOT_BACKUP_DIR)

The archive is streamed from tar straight into gpg/age and written mode 600. Restore:
    gpg -d FILE.tar.gz.gpg | tar xz        or   age -d -i KEY FILE.tar.gz.age | tar xz
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from . import core

ENCRYPTED = (".tar.gz.gpg", ".tar.gz.age")


def default_dir() -> Path:
    return Path(os.environ.get("JOBBOT_BACKUP_DIR") or Path.home() / "backup" / "jobbot").expanduser()


def _command(base: Path, recipient: str | None, passphrase_file: Path | None) -> tuple[list[str], Path, Path]:
    """(command, final path, partial path). The command writes the partial file."""
    if recipient and recipient.startswith("age1"):
        if not shutil.which("age"):
            raise core.JobbotError("age is not installed (apt install age), or use a gpg key")
        out = base.with_name(base.name + ".age")
        partial = out.with_name(out.name + ".partial")
        return ["age", "-r", recipient, "-o", str(partial)], out, partial
    if not shutil.which("gpg"):
        raise core.JobbotError("gpg is not installed (apt install gnupg)")
    out = base.with_name(base.name + ".gpg")
    partial = out.with_name(out.name + ".partial")
    cmd = ["gpg", "--quiet", "--yes", "--output", str(partial)]
    if recipient:
        return cmd + ["--encrypt", "--recipient", recipient], out, partial
    cmd += ["--symmetric", "--cipher-algo", "AES256"]
    if passphrase_file:
        mode = stat.S_IMODE(passphrase_file.stat().st_mode)
        if mode & 0o077:
            raise core.JobbotError(f"{passphrase_file} is mode {mode:o}; chmod 600 it first")
        cmd += ["--batch", "--pinentry-mode", "loopback", "--passphrase-file", str(passphrase_file)]
    return cmd, out, partial


def _check_destination(folder: Path) -> None:
    folder = folder.resolve()
    if folder.is_relative_to(core.ROOT.resolve()):
        raise core.JobbotError("Backups must not go inside the code checkout")
    if folder.is_relative_to(core.PRIVATE.resolve()):
        raise core.JobbotError("Backups must not go inside the private folder they back up")
    probe = folder
    while not probe.exists():
        probe = probe.parent
    inside_git = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=probe,
                                capture_output=True, text=True).stdout.strip() == "true"
    if inside_git:
        raise core.JobbotError(f"{folder} is inside a git repository; choose another folder")


def create(to: Path | None = None, recipient: str | None = None,
           passphrase_file: Path | None = None) -> Path:
    if not core.PRIVATE.exists():
        raise core.JobbotError(f"{core.PRIVATE} does not exist; nothing to back up")
    folder = Path(to).expanduser() if to else default_dir()
    _check_destination(folder)
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    pf = Path(passphrase_file).expanduser() if passphrase_file else None
    # Encrypt into a .partial file; it is renamed only after the encryptor succeeds.
    cmd, out, partial = _command(folder / f"jobbot-data-{stamp}.tar.gz", recipient, pf)
    snapshot = core.DATA / f".private-backup-{stamp}.db"
    old_umask = os.umask(0o077)                       # every file created here is mode 600
    proc = None
    try:
        db = _snapshot(snapshot)
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        live_db = {core.DB_PATH.name, core.DB_PATH.name + "-journal", core.DB_PATH.name + "-wal",
                   core.DB_PATH.name + "-shm"}

        def keep(t):
            name = Path(t.name).name
            in_data = Path(t.name).parent.name == core.DATA.name
            return None if name.startswith(".private-") or (db and in_data and name in live_db) else t
        try:
            with tarfile.open(fileobj=proc.stdin, mode="w|gz") as tar:
                _add_tree(tar, keep)
                if db:   # a consistent copy, even while the dashboard or a run is writing
                    tar.add(db, arcname=f"{core.PRIVATE.name}/{core.DB_PATH.relative_to(core.PRIVATE)}")
            proc.stdin.close()
        except BrokenPipeError:
            pass
        err = proc.stderr.read().decode(errors="replace")
        code = proc.wait()
    except BaseException:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait()
        partial.unlink(missing_ok=True)
        raise
    finally:
        os.umask(old_umask)
        snapshot.unlink(missing_ok=True)
    if code or not partial.exists() or partial.stat().st_size == 0:
        partial.unlink(missing_ok=True)
        raise core.JobbotError(f"encryption failed ({cmd[0]} exit {code}): {err.strip()[:300]}")
    os.chmod(partial, 0o600)
    partial.rename(out)
    core.log_decision("backup", None, "created", out.name)
    return out


def _add_tree(tar, keep) -> None:
    """Add the private folder file by file; a lock or journal file that vanishes mid-walk is
    skipped (logged) instead of aborting the backup."""
    for dirpath, dirnames, filenames in os.walk(core.PRIVATE):
        dirnames.sort()
        here = Path(dirpath)
        for name in [None, *sorted(filenames)]:
            path = here if name is None else here / name
            arcname = str(Path(core.PRIVATE.name) / path.relative_to(core.PRIVATE))
            try:
                tar.add(path, arcname=arcname, recursive=False, filter=keep)
            except FileNotFoundError:
                core.log_decision("backup", None, "skipped_vanished", arcname)


def _snapshot(target: Path) -> Path | None:
    """SQLite's online backup of the tracker: consistent while others write."""
    import sqlite3
    if not core.DB_PATH.exists() or not core.DB_PATH.is_relative_to(core.PRIVATE):
        return None
    src = sqlite3.connect(f"file:{core.DB_PATH}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def verify(path: Path, passphrase_file: Path | None = None) -> int:
    """Decrypt to a pipe and count archive members; nothing is written."""
    if path.name.endswith(".age"):
        raise core.JobbotError("verify age backups with: age -d -i KEY FILE | tar tz | wc -l")
    cmd = ["gpg", "--quiet", "--decrypt", str(path)]
    if passphrase_file:
        cmd[1:1] = ["--batch", "--pinentry-mode", "loopback", "--passphrase-file", str(passphrase_file)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|gz") as tar:
            count = sum(1 for _ in tar)
    except tarfile.TarError as e:
        proc.kill()
        raise core.JobbotError(f"{path.name} is not a readable backup: {e}") from e
    if proc.wait():
        raise core.JobbotError(f"gpg could not decrypt {path.name}: {proc.stderr.read().decode()[:300]}")
    return count


def plaintext_copies(folder: Path | None = None) -> list[Path]:
    """Unencrypted archives or data copies sitting in the backup folder."""
    folder = folder or default_dir()
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and not p.name.endswith(ENCRYPTED)
                  and (p.name.endswith((".tar", ".tar.gz", ".tgz", ".zip", ".db"))
                       or ".yaml" in p.name or ".tsv" in p.name))


def latest(folder: Path | None = None) -> Path | None:
    folder = folder or default_dir()
    found = [p for p in folder.glob("jobbot-data-*") if p.name.endswith(ENCRYPTED)] if folder.is_dir() else []
    # .partial files are failed or running backups, never "latest"
    return max(found, key=lambda p: p.stat().st_mtime, default=None)
