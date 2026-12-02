import io
import json
import subprocess
import hashlib

from pypdf import PdfWriter
import pytest
from agents import privacy


@pytest.fixture
def repo(env):
    path = env / 'repo'
    path.mkdir()
    for args in (['init', '-q'], ['config', 'user.name', 'Test Author'],
                 ['config', 'user.email', 'fixture@unit.invalid']):
        subprocess.run(['git', *args], cwd=path, check=True)
    return path


def git(repo, *args):
    return subprocess.check_output(['git', *args], cwd=repo, text=True).strip()


def commit(repo, message):
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', message)
    return git(repo, 'rev-parse', 'HEAD')


def update(head, old='0' * 40):
    return f'refs/heads/dev {head} refs/heads/dev {old}\n'


def test_push_scans_older_outgoing_commit_despite_clean_tip_and_worktree(repo):
    file = repo / 'notes.txt'
    file.write_text('Private alex@example.com')
    leak = commit(repo, 'first version')
    file.write_text('Clean version')
    head = commit(repo, 'cleaned version')
    assert privacy.run(repo) == []
    findings = privacy.scan_push(update(head), repo)
    assert any(leak[:12] in line and 'email' in line for line in findings)
    assert not any('alex@example.com' in line for line in findings)


def test_uncommitted_cleanup_cannot_hide_pushed_bytes(repo):
    file = repo / 'notes.txt'
    file.write_text('Alex Example')
    head = commit(repo, 'first version')
    file.write_text('Clean working copy')
    assert privacy.run(repo) == []
    assert privacy.scan_push(update(head), repo)


def test_unchanged_remote_history_and_deleted_refs_are_not_reintroduced(repo):
    (repo / 'notes.txt').write_text('Alex Example')
    old = commit(repo, 'already remote')
    (repo / 'notes.txt').write_text('Clean')
    head = commit(repo, 'cleanup')
    assert privacy.scan_push(update(head, old), repo) == []
    assert privacy.scan_push(update('0' * 40, head), repo) == []


def test_pdf_metadata_and_unreadable_binary_are_not_silently_skipped(repo):
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata({'/Author': 'Alex Example'})
    stream = io.BytesIO()
    writer.write(stream)
    (repo / 'resume.pdf').write_bytes(stream.getvalue())
    (repo / 'unknown.bin').write_bytes(b'\xff\x00\xaa')
    head = commit(repo, 'documents')
    findings = privacy.scan_push(update(head), repo)
    assert any('resume.pdf' in line and 'name' in line for line in findings)
    assert any('unknown.bin' in line and 'review required' in line for line in findings)


def test_reviewed_public_media_requires_exact_committed_hash(repo):
    path = repo / 'docs/assets'
    path.mkdir(parents=True)
    gif = path / 'demo.gif'
    gif.write_bytes(b'GIF89a\x00\xff')
    manifest = path / 'public-assets.json'
    manifest.write_text(json.dumps({'docs/assets/demo.gif': {
        'sha256': [hashlib.sha256(gif.read_bytes()).hexdigest()]}}))
    old = commit(repo, 'reviewed synthetic media')
    assert privacy.scan_push(update(old), repo) == []
    gif.write_bytes(b'GIF89a\x00\xfe')
    head = commit(repo, 'unreviewed change')
    assert any('demo.gif' in line for line in privacy.scan_push(update(head, old), repo))


def test_missing_profile_still_blocks_private_paths(repo, monkeypatch):
    from agents import core
    monkeypatch.setattr(core, 'DATA', repo / 'data')
    (repo / '.env').write_text('PASSWORD=private')
    head = commit(repo, 'private file')
    assert any('private file' in line for line in privacy.scan_push(update(head), repo))


def test_public_repository_exception_is_limited_to_that_repository():
    ids = {'alex-example': 'account handle'}
    repository = 'https://github.com/alex-example/jobbot'
    def inspect(url):
        return privacy.inspect_blob(url.encode(), 'README.md', ids, {}, [], repository)
    assert inspect(repository + '/actions/workflows/tests.yml/badge.svg') == []
    assert inspect(repository.upper() + '/issues') == []
    assert inspect(repository + '-private-notes')
    assert inspect('https://github.com/alex-example/profile')


def test_release_badge_exception_only_covers_the_configured_public_repository():
    ids = {'alex-example': 'account handle'}
    repository = 'https://github.com/alex-example/jobbot'
    badge = 'https://img.shields.io/github/v/release/alex-example/jobbot'

    def inspect(text):
        return privacy.inspect_blob(text.encode(), 'README.md', ids, {}, [], repository)

    assert inspect(f'[![Release]({badge})]({repository}/releases)') == []
    assert inspect(badge.upper() + '.svg?style=flat') == []
    for text in (badge + '-private', badge + '/private', badge.replace('/jobbot', '/notes'),
                 badge + '?label=alex-example', badge + ' alex-example',
                 badge.replace('img.shields.io', 'img.shields.io.evil.test')):
        assert inspect(text), text
    assert privacy.inspect_blob(badge.encode(), 'README.md', ids, {}, [], '')


def test_oversized_worktree_files_are_not_loaded_into_memory(repo, monkeypatch):
    large = repo / 'large.bin'
    with large.open('wb') as file:
        file.truncate(privacy.MAX_BYTES + 1)
    original = type(large).read_bytes
    def read(path):
        assert path != large, 'Oversized data must not be loaded'
        return original(path)
    monkeypatch.setattr(type(large), 'read_bytes', read)
    assert 'size limit' in privacy.scan([large], {}, repo)[0]


def test_forced_notes_archive_is_blocked_without_profile(repo, monkeypatch):
    from agents import core
    monkeypatch.setattr(core, 'DATA', repo / 'data')
    (repo / '.gitignore').write_text('data/applications.edits.json\n')
    data = repo / 'data'
    data.mkdir()
    (data / 'applications.edits.json').write_text('{"role": {"notes": "follow up"}}')
    git(repo, 'add', '-f', 'data/applications.edits.json')
    head = commit(repo, 'forced notes archive')
    findings = privacy.scan_push(update(head), repo)
    assert any('data/applications.edits.json: private file' in line for line in findings)


def test_new_tag_skips_history_the_remote_already_has(repo):
    (repo / '.env').write_text('PASSWORD=private')
    old = commit(repo, 'leak already published')
    (repo / '.env').unlink()
    clean = commit(repo, 'remove it')
    git(repo, 'remote', 'add', 'origin', 'https://example.invalid/repo.git')
    git(repo, 'update-ref', 'refs/remotes/origin/main', clean)   # origin already has both
    (repo / 'notes.txt').write_text('release notes')
    head = commit(repo, 'new work')
    tag = f'refs/tags/v1 {head} refs/tags/v1 {"0" * 40}\n'
    assert privacy.scan_push(tag, repo, remote_name='origin') == []
    # without a configured remote name (or with a URL) everything is scanned, as before
    for name in (None, 'https://example.invalid/repo.git', 'upstream', 'orig*'):
        assert any('.env' in line for line in privacy.scan_push(tag, repo, remote_name=name))
    # an unpublished leak on the new ref is still caught
    (repo / '.env').write_text('PASSWORD=private')
    leak = commit(repo, 'new leak')
    tag = f'refs/tags/v2 {leak} refs/tags/v2 {"0" * 40}\n'
    found = privacy.scan_push(tag, repo, remote_name='origin')
    assert found and all(line.startswith(leak[:12]) for line in found)


def test_scans_metadata_path_and_common_secret_formats_without_disclosing_values(repo):
    key = 'sk-' + 'ant-' + 'z' * 25
    oauth = '1' + '//' + 'u' * 30
    pem = '-----BEGIN ' + 'OPENSSH PRIVATE KEY-----'
    webhook = 'https://discord.com/api/' + 'webhooks/123/' + 'w' * 25
    (repo / 'logs.txt').write_text('\n'.join([key, oauth, pem, webhook]))
    (repo / 'Alex Example.md').write_text('irrelevant')
    git(repo, 'config', 'user.email', 'alex@example.com')
    head = commit(repo, 'mention Alex Example')
    findings = '\n'.join(privacy.scan_push(update(head), repo))
    for label in ('Git metadata', 'Git path (redacted)', 'Anthropic API key',
                  'Google OAuth refresh token', 'PEM private key', 'Discord webhook'):
        assert label in findings
    for private in ('Alex Example', 'alex@example.com', key, oauth, pem, webhook):
        assert private not in findings


def test_short_whole_identifiers_and_nested_private_paths():
    ids = privacy.identifiers({'person': {'name': 'Ada', 'links': {'code': 'https://github.com/ada'}}})
    assert privacy.inspect_blob(b'Ada contributed.', 'notes.txt', ids, {}, [])
    assert not privacy.inspect_blob(b'adaptable job search', 'notes.txt', ids, {}, [])
    assert privacy.inspect_blob(b'anything', 'nested/another/models.yaml', {}, {}, [])
    assert privacy.inspect_blob(b'anything', 'nested/.private-backup-20260101.db', {}, {}, [])
