"""Personal files live outside the checkout; nothing private can be committed."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agents import core, migrate, privacy

ROOT = Path(__file__).resolve().parent.parent


def _resolve(env: dict) -> str:
    code = 'from agents import core; print(core.PRIVATE, core.DATA, core.OUT, core.REPO_DATA, sep="|")'
    env = {k: v for k, v in os.environ.items() if not k.startswith('JOBBOT_')} | env
    return subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env,
                          capture_output=True, text=True, check=True).stdout.strip()


def test_default_private_folder_is_outside_the_checkout(tmp_path):
    private, data, out, repo_data = _resolve({'HOME': str(tmp_path)}).split('|')
    assert private == str(tmp_path / 'jobbot-data')
    assert (data, out) == (f'{private}/data', f'{private}/out')
    assert repo_data == str(ROOT / 'data')
    assert _resolve({'JOBBOT_HOME': str(tmp_path / 'x')}).startswith(str(tmp_path / 'x') + '|')
    # Sandboxes such as the demo keep everything inside the sandbox.
    assert _resolve({'JOBBOT_ROOT': str(tmp_path)}).startswith(str(tmp_path) + '|')


def _layout(tmp_path, monkeypatch):
    checkout, private = tmp_path / 'checkout', tmp_path / 'private'
    (checkout / 'data').mkdir(parents=True)
    subprocess.run(['git', 'init', '-q'], cwd=checkout, check=True)
    monkeypatch.setattr(core, 'PRIVATE', private)
    monkeypatch.setattr(core, 'DATA', private / 'data')
    monkeypatch.setattr(core, 'OUT', private / 'out')
    monkeypatch.setattr(core, 'REPO_DATA', checkout / 'data')
    return checkout, private


def test_migrate_moves_private_files_and_keeps_tracker_paths(tmp_path, monkeypatch):
    checkout, private = _layout(tmp_path, monkeypatch)
    (checkout / 'data/profile.yaml').write_text('person: {name: Alex Example}\n')
    (checkout / 'data/companies.yaml').write_text('companies: []\n')
    (checkout / 'models.yaml').write_text('mode: manual\n')
    (checkout / 'out/job1').mkdir(parents=True)
    (checkout / 'out/job1/resume.pdf').write_bytes(b'pdf')
    (checkout / 'research_paper').mkdir()
    (checkout / 'research_paper/paper.pdf').write_bytes(b'secret')
    assert migrate.run(dry_run=True, root=checkout)['moved'] == 4
    assert (checkout / 'data/profile.yaml').exists()           # dry run moves nothing
    assert migrate.run(root=checkout)['moved'] == 4
    for name in ('data/profile.yaml', 'models.yaml', 'out/job1/resume.pdf', 'research_paper/paper.pdf'):
        assert (private / name).exists() and not (checkout / name).exists()
    assert not (checkout / 'out').exists() and not (checkout / 'research_paper').exists()
    assert (private / 'data/companies.yaml').exists()          # your list becomes private
    assert (checkout / 'data/companies.yaml').exists()         # the public seed stays
    assert oct(private.stat().st_mode & 0o777) == '0o700'
    assert core.private_path('out/job1/resume.pdf') == private / 'out/job1/resume.pdf'
    assert privacy.layout_problems(checkout) == []


def test_migrate_never_overwrites_a_different_private_file(tmp_path, monkeypatch):
    checkout, private = _layout(tmp_path, monkeypatch)
    (checkout / 'data/profile.yaml').write_text('old\n')
    (private / 'data').mkdir(parents=True)
    (private / 'data/profile.yaml').write_text('new\n')
    with pytest.raises(core.JobbotError, match='different contents'):
        migrate.run(root=checkout)
    assert (checkout / 'data/profile.yaml').read_text() == 'old\n'
    (checkout / 'data/profile.yaml').write_text('new\n')        # identical: de-duplicated
    migrate.run(root=checkout)
    assert not (checkout / 'data/profile.yaml').exists()


def test_layout_problems_flag_leftovers_and_private_folder_in_git(tmp_path, monkeypatch):
    checkout, private = _layout(tmp_path, monkeypatch)
    (checkout / 'research_paper').mkdir()
    assert any('migrate-private' in p for p in privacy.layout_problems(checkout))
    private.mkdir()
    subprocess.run(['git', 'init', '-q'], cwd=private, check=True)
    assert any('inside a git repository' in p for p in privacy.layout_problems(checkout))
    monkeypatch.setattr(core, 'PRIVATE', checkout / 'mine')
    assert any('inside the code checkout' in p for p in privacy.layout_problems(checkout))


def test_pre_commit_scan_blocks_staged_details_and_fails_closed(tmp_path, monkeypatch):
    checkout, private = _layout(tmp_path, monkeypatch)
    git = lambda *a: subprocess.run(['git', *a], cwd=checkout, check=True, capture_output=True)
    (checkout / 'note.md').write_text('hello\n')
    git('add', 'note.md')
    assert any('no profile found' in p for p in privacy.scan_staged(checkout))
    (private / 'data').mkdir(parents=True)
    (private / 'data/profile.yaml').write_text('person: {name: Alexandra Example}\n')
    assert privacy.scan_staged(checkout) == []
    (checkout / 'note.md').write_text('by Alexandra Example\n')
    assert privacy.scan_staged(checkout) == []                 # unstaged edits are not committed
    git('add', 'note.md')
    assert privacy.scan_staged(checkout) == ['note.md:1 contains your name']
    (checkout / 'models.yaml').write_text('mode: manual\n')
    git('add', '-f', 'models.yaml')
    assert 'models.yaml: private file must not be tracked' in privacy.scan_staged(checkout)
