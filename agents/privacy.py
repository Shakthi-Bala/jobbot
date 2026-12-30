"""Keep personal details out of git.

    python jobbot.py privacy                  scan every file git tracks
    python jobbot.py privacy --install-hook   run the scan before each `git push`

The private profile (data/profile.yaml, gitignored) is the list of what must never be
committed: name, email, phone, city, profile links and handles, schools, thesis titles,
labs, employers and referees. Examples and tests use invented people; if a real detail
is pasted into one, the scan names the file and line and the push is refused.
Plain software: no AI, no network.
"""
from __future__ import annotations

import re
import hashlib
import io
import json
import os
import subprocess
import shlex
import sys
from pathlib import Path
from urllib.parse import urlsplit

from . import core

MIN_LEN = 5          # do not collect short fragments of longer names or organizations
MAX_BYTES = 2_000_000
HOOK = """#!/bin/sh
# Installed by `python jobbot.py privacy --install-hook`.
cd "$(git rev-parse --show-toplevel)" || exit 1
__HOME____PYTHON__ jobbot.py privacy __MODE__ || {
  echo "__ACTION__ refused: privacy check failed (see above)" >&2
  exit 1
}
"""
HOOKS = {'pre-push': ('--push --remote "$1"', 'push'), 'pre-commit': ('--staged', 'commit')}
SECRET_PATTERNS = {
    'Anthropic API key': r'sk-ant-[A-Za-z0-9_-]{20,}',
    'OpenAI API key': r'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}',
    'Google OAuth refresh token': r'1//[A-Za-z0-9_-]{20,}',
    'OAuth refresh token assignment': r'[\"\']?refresh[_-]?token[\"\']?\s*[:=]\s*[\"\']?[A-Za-z0-9_./~+-]{20,}',
    'PEM private key': r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----',
    'Discord webhook': r'https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9_-]{20,}',
    'GitHub token': r'(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})',
    'AWS access key ID': r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b',
    'Slack token': r'xox[baprs]-[A-Za-z0-9-]{20,}',
}
# Reviewed, already-public model selectors. Match the exact path and bytes, not
# a commit, filename pattern or secret substring. Never exempt real credentials.
LEGACY_MODELS = frozenset({
    '7a500f40dc4e70b63245410449ed8037f1a181d628726b227759cb1846031d35',
    '62b9295811d93c9c215c2a184afcb8bb7ae194327b6b0e099b839d1df5b6a16a',
})
ASSET_MANIFEST = 'docs/assets/public-assets.json'
PRIVATE_PATHS = ('.env', 'models.yaml', 'data/companies.old.yaml', 'data/profile.yaml', 'data/answers_bank.yaml', 'data/credentials.json',
                 'data/token.json', 'data/tracker.db', 'data/.gmail-alert-cursor', 'data/gmail_inbox.yaml',
                 'data/outlook.yaml',
                 'data/outlook_token.json', 'data/.outlook-cursor', 'data/master_resume.yaml',
                 'data/approved_bullets.yaml', 'data/decisions.tsv', 'data/daily_log.md',
                 'data/weekly_review.md', 'data/run.log', 'data/applications.xlsx',
                 'data/applications.edits.json', 'data/connectors.yaml',
                 '.streamlit/secrets.toml', 'my_resume/', 'research_paper/', 'data/uploads/', 'out/')


def _clean(value) -> str:
    return " ".join(re.sub(r"\s*\(.*?\)\s*", " ", str(value or "")).split())


def identifiers(profile: dict) -> dict[str, str]:
    """{lower-cased text to look for: what it is}. Derived only from the profile."""
    found: dict[str, str] = {}

    def add(value, label: str, minimum: int = MIN_LEN) -> None:
        text = _clean(value)
        if len(text) >= minimum:
            found.setdefault(text.casefold(), label)

    person = profile.get("person", {}) or {}
    add(person.get("name"), "name", 1)
    for part in str(person.get("name") or "").split():
        add(part, "name")
    email = str(person.get("email") or "")
    add(email, "email")
    add(email.split("@")[0], "email user name")
    phone = str(person.get("phone") or "")
    add(phone, "phone")
    digits = re.sub(r"\D", "", phone)
    if len(digits) >= 7:
        add(digits[-7:], "phone")
        add(f"{digits[-7:-4]}-{digits[-4:]}", "phone")
    add(person.get("location"), "home location")
    urls = list((person.get("links") or {}).values())
    for entry in profile.get("projects", []) or []:
        urls += list((entry.get("links") or {}).values())
    for url in urls:
        url = str(url or "")
        if not url:
            continue
        bare = re.sub(r"^https?://(www\.)?", "", url).rstrip("/")
        add(bare, "profile link")
        parsed = urlsplit(url if "://" in url else "https://" + url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        parts = [part for part in parsed.path.split("/") if part]
        # Arbitrary portfolio routes such as /projects/... are not identities.
        # Extract handles only from services whose account URL structure is known.
        if host in ("github.com", "gitlab.com") and parts:
            add(parts[0], "account handle", 1)
        elif host == "linkedin.com" and len(parts) >= 2 and parts[0] == "in":
            add(parts[1], "account handle", 1)
        elif host.endswith(".github.io"):
            add(host.removesuffix(".github.io"), "account handle", 1)
    for entry in profile.get("publications", []) or []:
        add(entry.get("title"), "unpublished or publication title")
    for entry in profile.get("education", []) or []:
        add(entry.get("school"), "school")
        add((entry.get("thesis") or {}).get("title"), "thesis title")
    for entry in profile.get("experience", []) or []:
        for key, label in (("org", "employer or lab"), ("employer", "employer"),
                           ("team", "lab or team"), ("verifier", "referee"),
                           ("advisor", "advisor")):
            add(entry.get(key), label)
    return found


def _git(root: Path, *args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise core.JobbotError("git is not installed on this machine; run the privacy scan "
                               "where you run `git push`") from e
    if out.returncode != 0:
        raise core.JobbotError("privacy scan needs a git repository")
    return out.stdout


def tracked_files(root: Path) -> list[Path]:
    out = _git(root, "ls-files", "-z")
    return [root / name for name in out.split("\0") if name]


def _git_bytes(root: Path, *args: str) -> bytes:
    result = subprocess.run(['git', *args], cwd=root, capture_output=True)
    if result.returncode:
        raise core.JobbotError('Cannot read the Git objects needed for the privacy scan')
    return result.stdout


def approved_assets(root: Path, commit: str | None = None) -> dict:
    if commit:
        try:
            raw = _git_bytes(root, 'show', f'{commit}:{ASSET_MANIFEST}' if commit != ':' else f':{ASSET_MANIFEST}')
        except core.JobbotError:
            return {}
    else:
        path = root / ASSET_MANIFEST
        raw = path.read_bytes() if path.exists() else b'{}'
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError('expected mapping')
        return data
    except (ValueError, UnicodeError) as e:
        raise core.JobbotError('Public asset manifest is invalid') from e


def public_repository(root: Path) -> str:
    try:
        remote = _git(root, 'config', '--get', 'remote.origin.url').strip()
    except core.JobbotError:
        return ''
    match = re.fullmatch(r'(?:git@github\.com:|https://github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?', remote)
    return 'https://github.com/' + match[1] if match else ''


def configured_secrets() -> list[bytes]:
    path = core.PRIVATE / '.env'
    values = []
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition('=')
            if sep and any(word in key.upper() for word in ('TOKEN', 'SECRET', 'API_KEY', 'WEBHOOK')):
                value = value.strip().strip('\"\'')
                if len(value) >= 16:
                    values.append(value.encode())
    for key, value in os.environ.items():
        if any(word in key.upper() for word in ('API_KEY', 'WEBHOOK', 'SECRET', 'TOKEN')) and len(value) >= 16:
            values.append(value.encode())
    return values


def _private_path(path: str) -> bool:
    parts = path.split('/')
    name = parts[-1].lower()
    return (any(path == p or p.endswith('/') and path.startswith(p) for p in PRIVATE_PATHS)
            or name in {Path(p).name for p in PRIVATE_PATHS if not p.endswith('/')}
            or name.startswith(('.env.', 'tracker.db-', '.private-backup-'))
            or (name.startswith('client_secret') and name.endswith('.json'))
            or name.endswith(('.gpg', '.age', '.answer.json', '.task.md'))
            or any(part in {'my_resume', 'research_paper', 'out'} for part in parts[:-1])
            or '/data/uploads/' in '/' + path)


def _labels(text: str, ids: dict[str, str]) -> set[str]:
    folded = ' '.join(text.casefold().split())
    return {label for needle, label in ids.items()
            if (re.search(r'(?<![^\W_])' + re.escape(needle) + r'(?![^\W_])', folded)
                if len(needle) < MIN_LEN else needle in folded)}


def _secret_labels(text: str) -> list[str]:
    return [label for label, pattern in SECRET_PATTERNS.items() if re.search(pattern, text, re.I)]


def inspect_metadata(text: str, where: str, ids: dict[str, str], secrets: list[bytes]) -> list[str]:
    findings = sorted(_labels(text, ids)) + _secret_labels(text)
    if any(secret in text.encode() for secret in secrets):
        findings.append('configured secret')
    return [f'{where}: contains {", ".join(findings)}'] if findings else []


def inspect_blob(data: bytes, path: str, ids: dict[str, str], assets: dict,
                 secrets: list[bytes], repository: str = '') -> list[str]:
    """Report categories only. Unknown binary assets require explicit review."""
    path_findings = inspect_metadata(path, 'Git path (redacted)', ids, secrets)
    if path_findings:
        return path_findings
    if _private_path(path):
        if path == 'models.yaml' and hashlib.sha256(data).hexdigest() in LEGACY_MODELS:
            return []
        return [f'{path}: private file must not be tracked']
    if any(secret in data for secret in secrets):
        return [f'{path}: contains a configured secret']
    approved = assets.get(path, {}).get('sha256', []) if isinstance(assets.get(path), dict) else []
    if path == 'docs/assets/jobbot-workflow.gif':
        approved = [*approved, '4f63b196444ab2a4560b7adba0adf553b61d58e670313231f9a10754d9a1c215']
    if Path(path).suffix.lower() in ('.png', '.jpg', '.jpeg', '.gif', '.webp') and hashlib.sha256(data).hexdigest() in approved:
        return []
    if len(data) > MAX_BYTES:
        return [f'{path}: exceeds privacy scan size limit; review required']
    try:
        pdf_without_text = False
        if Path(path).suffix.lower() == '.pdf':
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            text = '\n'.join(page.extract_text() or '' for page in reader.pages)
            pdf_without_text = not text.strip()
            text += '\n' + str(reader.metadata or '')
        else:
            text = data.decode('utf-8')
            if '\x00' in text:
                raise ValueError('binary data')
    except Exception:
        return [f'{path}: cannot inspect binary or document; review required']
    problems = [f'{path}: contains {label}' for label in _secret_labels(text)]
    if pdf_without_text:
        problems.append(f'{path}: PDF has no extractable text; review required')
    for number, line in enumerate(text.splitlines(), 1):
        # The configured public repository URL is intentional project attribution.
        if repository:
            line = re.sub(re.escape(repository) + r'''(?=$|[/\s?#)"'])''',
                          '<public-repository>', line, flags=re.I)
            repo = re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)', repository, re.I)
            if repo:
                # Only this repository's release badge is public attribution.
                # Leave query strings and any other identities visible to the scan.
                badge = 'https://img.shields.io/github/v/release/' + repo[1]
                line = re.sub(re.escape(badge) + r'''(?:\.svg)?(?=$|[\s?#)"'])''',
                              '<public-release-badge>', line, flags=re.I)
        folded = line.casefold()
        folded = ' '.join(folded.split())
        labels = sorted(_labels(line, ids))
        for needle, label in ids.items():
            if label != 'phone':
                continue
            digits = re.sub(r'\D', '', needle)
            if len(digits) >= 7 and re.search(
                    r'(?<!\d)' + r'[\s().+\-‐‑‒–—/]*'.join(digits) + r'(?!\d)', folded):
                labels = sorted(set(labels) | {'phone'})
        if labels:
            problems.append(f"{path}:{number} contains your {', '.join(labels)}")
    return problems


def scan(files: list[Path], ids: dict[str, str], root: Path | None = None) -> list[str]:
    """One line per hit: file:line and what kind of detail it is (the value is not echoed)."""
    problems = []
    assets = approved_assets(root) if root else {}
    repository = public_repository(root) if root else ''
    secrets = configured_secrets()
    for path in files:
        try:
            if not path.is_file():
                continue
            if path.stat().st_size > MAX_BYTES:
                problems.append(f'{path.name}: exceeds privacy scan size limit; review required')
                continue
            data = path.read_bytes()
        except OSError:
            problems.append(f'{path.name}: unreadable file; review required')
            continue
        shown = path.relative_to(root) if root and path.is_relative_to(root) else path
        problems.extend(inspect_blob(data, str(shown), ids, assets, secrets, repository))
    return problems


def profile_ids(root: Path | None = None) -> dict[str, str]:
    """Identifiers from your private profile, plus any copy still left inside the checkout."""
    root = root or core.ROOT
    ids: dict[str, str] = {}
    for path in (core.DATA / 'profile.yaml', root / 'data/profile.yaml'):
        if path.exists():
            ids.update(identifiers(core.load_yaml(path, default={})))
    return ids


def layout_problems(root: Path | None = None) -> list[str]:
    """Private files belong outside every git repository, including this one."""
    root = root or core.ROOT
    problems = []
    if core.PRIVATE != root:
        private = core.PRIVATE.resolve()
        if private.is_relative_to(root.resolve()):
            problems.append(f'private folder {private} is inside the code checkout; set JOBBOT_HOME elsewhere')
        elif private.exists() and subprocess.run(
                ['git', 'rev-parse', '--is-inside-work-tree'], cwd=private,
                capture_output=True, text=True).stdout.strip() == 'true':
            problems.append(f'private folder {private} is inside a git repository; move it out')
        left = [name for name in PRIVATE_PATHS if (root / name).exists()]
        if left:
            problems.append('private files still inside the checkout (run `python jobbot.py '
                            'migrate-private`): ' + ', '.join(left))
    return problems


def _require_ids(ids: dict[str, str]) -> list[str]:
    # A hook without a profile cannot recognise your details: refuse rather than pass blind.
    return [] if ids else [f'no profile found at {core.DATA / "profile.yaml"}; cannot check for '
                           'personal details (set JOBBOT_HOME if your data lives elsewhere)']


def run(root: Path | None = None) -> list[str]:
    root = root or core.ROOT
    ids = profile_ids(root)
    return layout_problems(root) + scan(tracked_files(root), ids, root)


def scan_staged(root: Path | None = None) -> list[str]:
    """Inspect the blobs about to be committed (pre-commit hook)."""
    root = root or core.ROOT
    ids = profile_ids(root)
    problems = _require_ids(ids)
    assets = approved_assets(root, ':')
    repository, secrets = public_repository(root), configured_secrets()
    paths = _git(root, 'diff', '--cached', '--name-only', '-z', '--diff-filter=ACMRT').split('\0')
    for path in filter(None, paths):
        problems.extend(inspect_blob(_git_bytes(root, 'show', f':{path}'), path, ids,
                                     assets, secrets, repository))
    return problems


def _known_remote(root: Path, name: str | None) -> str | None:
    """`name` if it is a configured remote (not a URL or glob), else None."""
    if not name or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name):
        return None
    try:
        return name if _git(root, 'config', '--get', f'remote.{name}.url').strip() else None
    except core.JobbotError:
        return None


def scan_push(updates: str, root: Path | None = None, remote_name: str | None = None,
              *, public_only: bool = False) -> list[str]:
    """Inspect committed blobs in every outgoing commit, independent of worktree.

    A new ref (new branch or tag) skips commits the destination remote already has,
    per its remote-tracking refs; without a configured remote name, all are scanned."""
    root = root or core.ROOT
    ids = {} if public_only else profile_ids(root)
    remote_name = _known_remote(root, remote_name)
    commits = set()
    for line in updates.splitlines():
        fields = line.split()
        if len(fields) != 4:
            raise core.JobbotError('Invalid pre-push ref update')
        _, local, _, remote = fields
        if not all(re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', sha) for sha in (local, remote)):
            raise core.JobbotError('Invalid pre-push object ID')
        if set(local) == {'0'}:
            continue  # deleting a ref introduces no objects
        args = ['rev-list', local]
        if set(remote) != {'0'}:
            try:
                _git_bytes(root, 'cat-file', '-e', remote)
            except core.JobbotError:
                pass  # unknown remote ancestor: conservatively scan all local commits
            else:
                args += ['--not', remote]
        elif remote_name:
            args += ['--not', f'--remotes={remote_name}']  # already published there
        commits.update(_git(root, *args).splitlines())
    return scan_commits(sorted(commits), root, ids, require_profile=not public_only)


def scan_commits(commits, root: Path, ids: dict[str, str], *, require_profile: bool = False) -> list[str]:
    seen, problems = set(), _require_ids(ids) if commits and require_profile else []
    repository, secrets = public_repository(root), configured_secrets()
    for commit in sorted(commits):
        metadata = _git(root, 'log', '-1', '--format=%an%n%ae%n%cn%n%ce%n%B', commit)
        # The exact public project account's noreply address is intentional attribution.
        public_owner = repository.removeprefix('https://github.com/').split('/')[0] if repository else ''
        if public_owner:
            metadata = re.sub(r'(?im)^(?:\d+\+)?' + re.escape(public_owner)
                              + r'@users\.noreply\.github\.com$', '', metadata)
        problems.extend(inspect_metadata(metadata, f'{commit[:12]} Git metadata', ids, secrets))
        assets = approved_assets(root, commit)
        paths = _git(root, 'diff-tree', '--root', '-r', '-m', '--no-commit-id',
                     '--diff-filter=ACMRT', '--name-only', '-z', commit).split('\0')
        for path in filter(None, paths):
            path_findings = inspect_metadata(path, f'{commit[:12]} Git path (redacted)', ids, secrets)
            if path_findings:
                problems.extend(path_findings)
                continue
            oid = _git(root, 'rev-parse', f'{commit}:{path}').strip()
            key = (oid, path, json.dumps(assets, sort_keys=True))
            if key in seen:
                continue
            seen.add(key)
            if _git(root, 'cat-file', '-t', oid).strip() != 'blob':
                continue
            if int(_git(root, 'cat-file', '-s', oid)) > MAX_BYTES:
                problems.append(f'{commit[:12]} {path}: exceeds privacy scan size limit; review required')
                continue
            findings = inspect_blob(_git_bytes(root, 'cat-file', 'blob', oid), path, ids,
                                    assets, secrets, repository)
            problems.extend(f'{commit[:12]} {finding}' for finding in findings)
    return problems


def install_hook(root: Path | None = None) -> list[Path]:
    """Scan staged files before every commit and outgoing commits before every push."""
    root = root or core.ROOT
    home = f"JOBBOT_HOME={shlex.quote(os.environ['JOBBOT_HOME'])} " if os.environ.get('JOBBOT_HOME') else ''
    installed = []
    for name, (mode, action) in HOOKS.items():
        hook = (root / _git(root, "rev-parse", "--git-path", f"hooks/{name}").strip()).resolve()
        if hook.exists() and "jobbot.py privacy" not in hook.read_text():
            raise core.JobbotError(f"{hook} already exists; add `python3 jobbot.py privacy {mode}` to it by hand")
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(HOOK.replace('__PYTHON__', shlex.quote(sys.executable)).replace('__MODE__', mode)
                        .replace('__ACTION__', action).replace('__HOME__', home))
        hook.chmod(0o755)
        installed.append(hook)
    return installed
