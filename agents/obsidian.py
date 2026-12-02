"""Write one Obsidian note per job, plus a dashboard note.

    python jobbot.py obsidian [--dry-run]

Configure in the private data/connectors.yaml:

    obsidian:
      vault: ~/Documents/Vault        # the folder Obsidian opened as a vault
      folder: Jobs                    # notes go here
      statuses: [shortlisted, packet_drafted, reviewed, ready_for_review, needs_input,
                 applied, responded, interview, offer, rejected]   # which jobs get notes
      include_strengths: false        # strengths quote your evidence; off by default

jobbot owns the frontmatter keys it writes and the block between its markers; your
own text, tags and extra frontmatter are kept.

Two-way, kept safe: tick the `i_applied` checkbox property (or a `- [x] Applied` task in
your notes) and the next sync reminds you to run `python jobbot.py mark-applied JOB_ID --list-resumes`.
The note never records the application itself: use mark-applied to select the
résumé you sent. Notes are found by `jobbot_id`, so you
may rename or move them inside the folder. A vault inside a git repository is refused
unless `allow_git: true`, so job notes never reach a remote by accident.
Plain software: no AI, no network.
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
import re
import subprocess
from pathlib import Path
from urllib.parse import quote

import yaml

from . import core

START, END = "<!-- jobbot:start (generated; edits here are replaced) -->", "<!-- jobbot:end -->"
DASHBOARD = "_jobbot Dashboard.md"
DEFAULT_STATUSES = ["shortlisted", "packet_drafted", "reviewed", "ready_for_review", "needs_input",
                    "applied", "responded", "interview", "offer", "rejected"]
FRONT_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.S)


def config_present() -> bool:
    return bool((core.load_yaml(core.DATA / "connectors.yaml", default={}) or {}).get("obsidian"))


def config() -> dict:
    cfg = (core.load_yaml(core.DATA / "connectors.yaml", default={}) or {}).get("obsidian") or {}
    if not cfg.get("vault"):
        raise core.JobbotError(f"Add `obsidian: {{vault: ...}}` to {core.DATA / 'connectors.yaml'}")
    return cfg


def folder(cfg: dict) -> Path:
    vault = Path(cfg["vault"]).expanduser().resolve()
    if not (vault / ".obsidian").is_dir():
        raise core.JobbotError(f"{vault} is not an Obsidian vault (no .obsidian folder)")
    if vault.is_relative_to(core.ROOT.resolve()):
        raise core.JobbotError("The vault must not be inside the jobbot code checkout")
    git = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=vault,
                         capture_output=True, text=True).stdout.strip() == "true"
    if git and not cfg.get("allow_git"):
        raise core.JobbotError(f"{vault} is inside a git repository; job notes could be pushed. "
                               "Set `allow_git: true` only if that repository is private")
    target = (vault / cfg.get("folder", "Jobs")).resolve()
    if not target.is_relative_to(vault):
        raise core.JobbotError("`folder` must stay inside the vault")
    return target


def _pay(r) -> str:
    if r["comp_max"] is None:
        return "not listed"
    return (f"${r['comp_min']:,}–${r['comp_max']:,}" if r["comp_min"] is not None else f"up to ${r['comp_max']:,}")


def _items(raw) -> list[str]:
    values = json.loads(raw) if raw else []
    return [v.get("text", "") if isinstance(v, dict) else str(v) for v in values]


def _link(path: Path) -> str:
    return f"[{path.name}](file://{quote(str(path))})"


def _cell(text) -> str:
    return " ".join(str(text or "—").replace("|", "\\|").split())


def _block(r, fit, packet: Path | None, cfg: dict) -> str:
    lines = [START, "", "| | |", "|---|---|", f"| Company | {_cell(r['company'])} |", f"| Role | {_cell(r['title'])} |",
             f"| Location | {_cell(r['location'])} |", f"| Pay | {_pay(r)} |", f"| Status | {r['status']} |"]
    if fit:
        lines.append(f"| Fit | {fit['score']} ({fit['decision']}) |")
    if r["url"]:
        lines.append(f"| Posting | [open]({r['url']}) |")
    if fit:
        sections = [("Gaps", fit["gaps_json"]), ("Unknowns", fit["unknowns_json"]),
                    ("Questions to ask", fit["questions_json"])]
        if cfg.get("include_strengths"):
            sections.insert(0, ("Strengths", fit["strengths_json"]))
        for title, raw in sections:
            items = _items(raw)
            if items:
                lines += ["", f"### {title}", *[f"- {i}" for i in items]]
        quotes = [q.get("quote", "") for q in json.loads(fit["restrictions_json"] or "[]") if isinstance(q, dict)]
        if quotes:
            lines += ["", "### Restrictions (quoted)", *[f"> {' '.join(q.split())}" for q in quotes if q]]
    if packet and packet.is_dir():
        files = [p for p in sorted(packet.iterdir()) if p.suffix in (".pdf", ".md") and p.is_file()]
        if files:
            lines += ["", "### Packet", *[f"- {_link(p)}" for p in files]]
    lines += ["", END]
    return "\n".join(lines)


USER_DEFAULTS = {"i_applied": False}      # yours: set once if missing, never overwritten
TICKED_RE = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+(?:I\s+)?applied\b", re.I | re.M)
RECORDED = ("applied", "responded", "interview", "rejected", "offer", "closed")


class UnreadableNote(ValueError):
    """Frontmatter that is not a YAML mapping: never rewrite it, or your keys would be lost."""


def _meta(text: str, strict: bool = False) -> dict:
    m = FRONT_RE.match(text)
    try:
        meta = (yaml.safe_load(m.group(1)) or {}) if m else {}
    except yaml.YAMLError as e:
        if strict:
            raise UnreadableNote(str(e).splitlines()[0]) from e
        return {}
    if not isinstance(meta, dict):
        if strict:
            raise UnreadableNote("frontmatter is not a mapping")
        return {}
    return meta


def ticked_applied(text: str) -> bool:
    """You marked the note applied: the checkbox property, or a ticked task outside jobbot's block."""
    if _meta(text).get("i_applied") is True:
        return True
    body = FRONT_RE.sub("", text, count=1)
    if START in body and END in body:
        before, rest = body.split(START, 1)
        body = before + rest.split(END, 1)[1]
    return bool(TICKED_RE.search(body))


def _merge_frontmatter(raw: str, original: dict, updates: dict) -> str:
    """Patch differing managed values by YAML source offsets; keep comments and user keys."""
    node = yaml.compose(raw, Loader=yaml.SafeLoader)
    if not isinstance(node, yaml.MappingNode) or node.flow_style:
        raise UnreadableNote('frontmatter must use a block mapping')
    positions = {key.value: value for key, value in node.value if isinstance(key, yaml.ScalarNode)}
    if len(positions) != len(node.value):
        raise UnreadableNote('duplicate or complex frontmatter keys')
    changes = []
    for key, value in updates.items():
        if key not in positions or original[key] == value:
            continue
        old = positions[key]
        if old.start_mark.index > old.end_mark.index:
            raise UnreadableNote('managed value uses an unsupported YAML alias')
        replacement = yaml.safe_dump(value, allow_unicode=True, default_flow_style=True).removesuffix('...\n').rstrip()
        start, end = old.start_mark.index, old.end_mark.index
        # YAML aliases can refer outside their immediate value. Refuse an edit
        # rather than accidentally changing user-owned data or dropping anchor users.
        if raw[start:end].lstrip().startswith(('&', '*')):
            raise UnreadableNote('managed value uses a YAML anchor or alias')
        if isinstance(old, (yaml.SequenceNode, yaml.MappingNode)) and not old.flow_style:
            # Composer's block end may absorb blank lines, comments and leading
            # indentation of the following property. Stop at the last real token.
            tokens = [t for t in yaml.scan(raw) if start <= t.start_mark.index < end
                      and t.end_mark.index > t.start_mark.index]
            end = tokens[-1].end_mark.index if tokens else end
            # Preserve standalone and trailing comments by leaving them in place.
            # A changed block with comments is kept intact rather than guessed at.
            if '#' in raw[start:end]:
                raise UnreadableNote(f'cannot safely change commented block value {key}')
            replacement = '  ' + replacement
        elif start and raw[start - 1] == ':':
            replacement = ' ' + replacement
        changes.append((start, end, replacement))
    for start, end, replacement in sorted(changes, reverse=True):
        raw = raw[:start] + replacement + raw[end:]
    missing = {k: v for k, v in updates.items() if k not in positions}
    return raw.rstrip('\n') + ('\n' + yaml.safe_dump(missing, sort_keys=False, allow_unicode=True).rstrip() if missing else '')


def _read_note(path: Path) -> tuple[str, tuple[int, ...] | None]:
    def stamp(info):
        return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_mode)
    try:
        with path.open(encoding='utf-8', newline='') as f:
            before = stamp(os.fstat(f.fileno()))
            text = f.read()
            if before != stamp(os.fstat(f.fileno())):
                raise UnreadableNote('edited while reading; retry sync')
            if path.is_symlink():
                raise UnreadableNote('symlinked note')
            return text, before
    except FileNotFoundError:
        return '', None


def _replace_note(path: Path, text: str, snapshot: tuple[str, tuple[int, ...] | None]) -> None:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.jobbot-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
            if snapshot[1] is not None:
                os.fchmod(f.fileno(), stat.S_IMODE(snapshot[1][-1]))
        if _read_note(path) != snapshot:
            raise UnreadableNote('edited since reading; retry sync')
        if snapshot[1] is None:
            try:
                os.link(temporary, path)  # no overwrite if Obsidian just created the file
            except FileExistsError as e:
                raise UnreadableNote('created while syncing; retry sync') from e
        else:
            os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def render(existing: str, front: dict, block: str) -> str:
    """Merge into an existing note, keeping everything jobbot does not own."""
    m = FRONT_RE.match(existing)
    meta = _meta(existing, strict=True)
    body = existing[m.end():] if m else existing
    updates = front | {k: v for k, v in USER_DEFAULTS.items() if k not in meta}
    header = (_merge_frontmatter(m.group(1), meta, updates) if m else
              yaml.safe_dump(updates, sort_keys=False, allow_unicode=True).rstrip())
    if START in body and END in body:
        before, rest = body.split(START, 1)
        body = before + block + rest.split(END, 1)[1]
    else:
        body = (f"\n{block}\n\n## My notes\n\n" + body.lstrip()) if not body.strip() else f"{block}\n\n{body.lstrip()}"
    return "---\n" + header + "\n---\n" + body.lstrip("\n")


def _index(target: Path) -> dict[str, Path]:
    found = {}
    for note in target.rglob("*.md"):
        m = FRONT_RE.match(note.read_text(encoding="utf-8", errors="replace")[:4000])
        jid = re.search(r"^jobbot_id:\s*['\"]?([\w-]+)", m.group(1), re.M) if m else None
        if jid:
            found[jid.group(1)] = note
    return found


def _name(r) -> str:
    clean = lambda s: re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", s).strip()
    return f"{clean(r['company'])} - {clean(r['title'])} ({r['id'][:6]}).md"


def sync(dry_run: bool = False, cfg: dict | None = None) -> dict:
    cfg = cfg or config()
    target = folder(cfg)
    statuses = cfg.get("statuses") or DEFAULT_STATUSES
    conn = core.connect()
    known = _index(target) if target.exists() else {}
    rows = [dict(r) for r in conn.execute('SELECT * FROM jobs ORDER BY company, title')
            if r['status'] in statuses or r['id'] in known]
    for r in rows:
        if not r['active'] and r['status'] not in RECORDED:
            r['status'] = 'closed'  # legacy rows marked inactive without a status transition
    rows = [r for r in rows if r['status'] in statuses or r['id'] in known]
    written = created = 0
    conflicts = []
    entries, reminders = [], []
    for r in rows:
        fit = conn.execute("SELECT * FROM fit WHERE job_id=?", (r["id"],)).fetchone()
        packet = core.job_dir(r["id"], conn, create=False)
        front = {"jobbot_id": r["id"], "company": r["company"], "role": r["title"], "status": r["status"],
                 "pay": _pay(r), "fit": fit["score"] if fit else None, "posting": r["url"],
                 "tags": ["job"]}
        note = known.get(r["id"]) or target / _name(r)
        try:
            snapshot = _read_note(note)
            old = snapshot[0]
            mine = _meta(old, strict=True).get("tags") if old else None
            if isinstance(mine, list):
                front["tags"] = list(dict.fromkeys(["job", *mine]))
            new = render(old, front, _block(r, fit, packet, cfg))
            if new != old and not dry_run:
                note.parent.mkdir(parents=True, exist_ok=True)
                _replace_note(note, new, snapshot)
        except UnreadableNote as e:
            conflicts.append(note.name)
            core.warn(f"obsidian: left {note.name} unchanged ({e})")
            entries.append((r, note))
            continue
        entries.append((r, note))
        if old and r["status"] not in RECORDED and ticked_applied(old):
            reminders.append({"job_id": r["id"], "note": note, "label": f"{r['title']}, {r['company']}"})
        if new != old:
            written += 1
            created += snapshot[1] is None
    if not dry_run:
        dashboard(target, entries, reminders)
    return {"notes": len(rows), "written": written, "created": created, "folder": target,
            "reminders": reminders, "conflicts": conflicts}


def dashboard(target: Path, entries, reminders=()) -> Path:
    path = target / DASHBOARD
    snapshot = _read_note(path)
    old = snapshot[0]
    if snapshot[1] and (START not in old or END not in old):
        raise core.JobbotError(f"{path} exists and was not written by jobbot; rename it first")
    lines = ["# jobbot dashboard", "", START, ""]
    if reminders:
        lines += ["## Ticked applied, not recorded yet", "",
                  "List archived résumés, then choose which version you sent:", ""]
        lines += [f"- [[{m['note'].stem}]]: `python jobbot.py mark-applied {m['job_id']} --list-resumes`" for m in reminders]
        lines.append("")
    for status in DEFAULT_STATUSES + [s for s in core.STATUSES if s not in DEFAULT_STATUSES]:
        group = [(r, n) for r, n in entries if r["status"] == status]
        if group:
            lines += [f"## {status} ({len(group)})", "", "| Job | Pay | Location |", "|---|---|---|"]
            lines += [f"| [[{n.stem}]] | {_pay(r)} | {_cell(r['location'])} |" for r, n in group]
            lines.append("")
    lines += [f"_Updated {core.now()[:16].replace('T', ' ')} UTC by `python jobbot.py obsidian`._", "", END, ""]
    target.mkdir(parents=True, exist_ok=True)
    generated = "\n".join(lines)
    if old:
        left, _, remaining = old.partition(START)
        _, _, right = remaining.partition(END)
        generated = left + generated[generated.index(START):generated.index(END) + len(END)] + right
    if generated != old:
        try:
            _replace_note(path, generated, snapshot)
        except UnreadableNote as e:
            core.warn(f"obsidian: left dashboard unchanged ({e})")
    return path
