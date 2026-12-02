import os
import shutil
import subprocess

import pytest

from agents import backup, core, doctor

needs_gpg = pytest.mark.skipif(not shutil.which("gpg"), reason="gpg not installed")


@pytest.fixture
def gpg_home(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("gpg")
    home = base / "gnupg"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(home))
    secret = base / "pass"
    secret.write_text("correct horse battery staple\n")
    secret.chmod(0o600)
    yield secret
    subprocess.run(["gpgconf", "--kill", "gpg-agent"], capture_output=True)


@pytest.fixture
def outside(tmp_path_factory):
    return tmp_path_factory.mktemp("outside")


@needs_gpg
def test_encrypted_backup_round_trip(env, outside, gpg_home):
    (core.DATA / "secret.txt").write_text("PRIVATE-MARKER")
    out = backup.create(outside / "bk", passphrase_file=gpg_home)
    assert out.name.endswith(".tar.gz.gpg") and oct(out.stat().st_mode)[-3:] == "600"
    assert b"PRIVATE-MARKER" not in out.read_bytes()
    assert backup.verify(out, gpg_home) > 3
    assert backup.latest(out.parent) == out


@needs_gpg
def test_refuses_loose_passphrase_file_and_unsafe_destinations(env, outside, gpg_home):
    gpg_home.chmod(0o644)
    with pytest.raises(core.JobbotError, match="chmod 600"):
        backup.create(outside / "bk", passphrase_file=gpg_home)
    with pytest.raises(core.JobbotError, match="private folder"):
        backup.create(core.DATA / "bk", passphrase_file=gpg_home)
    repo = outside / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    gpg_home.chmod(0o600)
    with pytest.raises(core.JobbotError, match="git repository"):
        backup.create(repo / "bk", passphrase_file=gpg_home)


def test_doctor_flags_plaintext_and_missing_backups(env, tmp_path, monkeypatch):
    folder = tmp_path / "bk"
    folder.mkdir()
    monkeypatch.setenv("JOBBOT_BACKUP_DIR", str(folder))
    (folder / "pre-migrate.tar.gz").write_text("x")
    (folder / "profile.yaml.bak").write_text("x")
    text = " ".join(r[2] for r in doctor.backups())
    assert "2 unencrypted" in text and "no encrypted backup" in text
    (folder / "pre-migrate.tar.gz").unlink()
    (folder / "profile.yaml.bak").unlink()
    (folder / "jobbot-data-20260101-000000.tar.gz.gpg").write_text("x")
    assert doctor.backups()[0][0] == doctor.OK


def test_doctor_finds_stray_private_copies(env, tmp_path):
    stray = tmp_path / "home" / "Downloads" / "data"
    stray.mkdir(parents=True)
    (stray / "approved_bullets.yaml").write_text("x")
    deep = tmp_path / "home" / "Documents" / "a" / "b" / "c" / "d"
    deep.mkdir(parents=True)
    (deep / "tracker.db").write_text("x")                 # deeper than the scan: ignored
    out = doctor.stray_copies(tmp_path / "home")
    assert len(out) == 1 and str(stray) in out[0][2] and out[0][0] == doctor.WARN


@needs_gpg
def test_failed_archive_leaves_no_backup_and_db_is_snapshotted(env, outside, gpg_home, monkeypatch):
    import tarfile
    conn = core.connect()
    conn.execute("INSERT INTO jobs (id, company, title) VALUES ('j1', 'A', 'T')")
    conn.commit()
    out = backup.create(outside / "ok", passphrase_file=gpg_home)
    names = subprocess.run(f"gpg --batch --pinentry-mode loopback --passphrase-file {gpg_home} -d {out} | tar tz",
                           shell=True, capture_output=True, text=True).stdout.split()
    assert names.count(f"{core.PRIVATE.name}/data/tracker.db") == 1
    assert not any(".private-" in n for n in names) and not list(core.DATA.glob(".private-backup-*"))

    real_add = tarfile.TarFile.add

    def boom(self, name, *a, **kw):
        real_add(self, name, *a, **kw)
        raise PermissionError("unreadable")
    monkeypatch.setattr(tarfile.TarFile, "add", boom)
    with pytest.raises(PermissionError):
        backup.create(outside / "bad", passphrase_file=gpg_home)
    assert list((outside / "bad").iterdir()) == []


def test_vanishing_files_are_skipped(env, monkeypatch):
    import io
    import tarfile
    (core.DATA / "keep.txt").write_text("x")
    real_add = tarfile.TarFile.add

    def flaky(self, name, *a, **kw):
        if str(name).endswith("keep.txt"):
            raise FileNotFoundError("gone")
        return real_add(self, name, *a, **kw)
    monkeypatch.setattr(tarfile.TarFile, "add", flaky)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w|gz") as tar:
        backup._add_tree(tar, lambda t: t)
    assert "skipped_vanished" in core.DECISIONS_PATH.read_text()
