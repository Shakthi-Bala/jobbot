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
your notes) and the next sync reminds you to run `python jobbot.py mark-applied JOB_ID`.
The note never records the application itself: only mark-applied knows exactly which
résumé you sent. Notes are found by `jobbot_id`, so you
may rename or move them inside the folder. A vault inside a git repository is refused
unless `allow_git: true`, so job notes never reach a remote by accident.
Plain software: no AI, no network.
"""
from __future__ import annotations

import json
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


def render(existing: str, front: dict, block: str) -> str:
    """Merge into an existing note, keeping everything jobbot does not own."""
    m = FRONT_RE.match(existing)
    meta = _meta(existing, strict=True)
    body = existing[m.end():] if m else existing
    meta = front | {k: v for k, v in meta.items() if k not in front}
    for key, value in USER_DEFAULTS.items():
        meta.setdefault(key, value)
    if START in body and END in body:
        before, rest = body.split(START, 1)
        body = before + block + rest.split(END, 1)[1]
    else:
        body = (f"\n{block}\n\n## My notes\n\n" + body.lstrip()) if not body.strip() else f"{block}\n\n{body.lstrip()}"
    return "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip() + "\n---\n" + body.lstrip("\n")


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
    rows = conn.execute(f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(statuses))}) "
                        f"ORDER BY company, title", statuses).fetchall()
    known = _index(target) if target.exists() else {}
    written = created = 0
    entries, reminders = [], []
    for r in rows:
        fit = conn.execute("SELECT * FROM fit WHERE job_id=?", (r["id"],)).fetchone()
        packet = core.job_dir(r["id"], conn, create=False)
        front = {"jobbot_id": r["id"], "company": r["company"], "role": r["title"], "status": r["status"],
                 "pay": _pay(r), "fit": fit["score"] if fit else None, "posting": r["url"],
                 "tags": ["job"]}
        note = known.get(r["id"]) or target / _name(r)
        old = note.read_text(encoding="utf-8") if note.exists() else ""
        try:
            mine = _meta(old, strict=True).get("tags") if old else None
            if isinstance(mine, list):
                front["tags"] = list(dict.fromkeys(["job", *mine]))
            new = render(old, front, _block(r, fit, packet, cfg))
        except UnreadableNote as e:
            core.warn(f"obsidian: left {note.name} unchanged; fix its frontmatter ({e})")
            entries.append((r, note))
            continue
        entries.append((r, note))
        if old and r["status"] not in RECORDED and ticked_applied(old):
            reminders.append({"job_id": r["id"], "note": note, "label": f"{r['title']}, {r['company']}"})
        if new != old:
            written += 1
            created += not old
            if not dry_run:
                note.parent.mkdir(parents=True, exist_ok=True)
                note.write_text(new, encoding="utf-8")
    if not dry_run:
        dashboard(target, entries, reminders)
    return {"notes": len(rows), "written": written, "created": created, "folder": target,
            "reminders": reminders}


def dashboard(target: Path, entries, reminders=()) -> Path:
    path = target / DASHBOARD
    if path.exists() and START not in path.read_text(encoding="utf-8"):
        raise core.JobbotError(f"{path} exists and was not written by jobbot; rename it first")
    lines = ["# jobbot dashboard", "", START, ""]
    if reminders:
        lines += ["## Ticked applied, not recorded yet", "",
                  "Run these yourself; they record which résumé you sent:", ""]
        lines += [f"- [[{m['note'].stem}]]: `python jobbot.py mark-applied {m['job_id']}`" for m in reminders]
        lines.append("")
    for status in DEFAULT_STATUSES + [s for s in core.STATUSES if s not in DEFAULT_STATUSES]:
        group = [(r, n) for r, n in entries if r["status"] == status]
        if group:
            lines += [f"## {status} ({len(group)})", "", "| Job | Pay | Location |", "|---|---|---|"]
            lines += [f"| [[{n.stem}]] | {_pay(r)} | {_cell(r['location'])} |" for r, n in group]
            lines.append("")
    lines += [f"_Updated {core.now()[:16].replace('T', ' ')} UTC by `python jobbot.py obsidian`._", "", END, ""]
    target.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
