"""Job sites jobbot may not fetch itself (Dice, robotjobsboard and other aggregators).

Their search pages forbid robots or sit behind bot checks, so jobbot never requests them.
Two routes instead:

- Browser handoff: list the search pages under `browse:` in data/companies.yaml. A connected
  assistant opens each in its own browser, as the user would, and adds postings through MCP
  (`pages_to_browse`, then `add_job` or `run ingest`); see
  skills/jobbot-mode/playbooks/job-board-search.md.
- Boards from links: `boards --from FILE` reads a page you saved (or any text with links),
  finds Greenhouse, Lever and Ashby boards, checks each against its public API and prints
  companies.yaml lines for the ones not polled yet. Daily discovery then covers them.
- Alert emails: job links to Dice, LinkedIn, Indeed or Workday are never fetched; they are
  queued in out/alerts/needs_description.md (and MCP `postings_to_add`) for pasting.

    browse:
      - {name: dice, url: "https://www.dice.com/jobs?q=entry+level+robotics+engineer"}

Plain software: no AI, no requests to the aggregator sites.
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, timedelta
from urllib.parse import unquote

import httpx

from . import core, discover

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
# A board root or posting on one of the three public ATSs. Paths after the slug are ignored.
BOARD_RE = re.compile(
    r"https?://(?:(?:boards|job-boards)(?P<eu>\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?(?P<gh>[\w-]+)"
    r"|jobs\.lever\.co/(?P<lever>[\w.-]+)"
    r"|jobs\.ashbyhq\.com/(?P<ashby>[\w.%-]+))", re.I)
# Job pages in alert emails that jobbot must not fetch: site -> (pattern, canonical URL).
JOB_PAGES = {
    "dice": (re.compile(r"https?://(?:www\.)?dice\.com/job-detail/([\w-]+)", re.I),
             "https://www.dice.com/job-detail/{}"),
    "linkedin": (re.compile(r"https?://(?:www\.)?linkedin\.com/(?:comm/)?jobs/view/(\d+)", re.I),
                 "https://www.linkedin.com/jobs/view/{}"),
    "indeed": (re.compile(r"https?://(?:www\.)?indeed\.com/(?:viewjob|rc/clk)\?\S*?\bjk=([0-9a-f]+)", re.I),
               "https://www.indeed.com/viewjob?jk={}"),
    "workday": (re.compile(r"https?://([\w.-]+\.myworkdayjobs\.com/[^\s\"'<>?#]+/job/[^\s\"'<>?#]+)", re.I),
                "https://{}"),
}
ANCHOR_RE = re.compile(r"<a\b[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
GENERIC_TEXT = re.compile(r"^(?:view|apply|see|more|details|view job|apply now|see job|learn more|here)\W*$", re.I)
ALERT_QUEUE_DAYS = 21
NOT_SLUGS = {"embed", "api", "v1", "static", "assets", "favicon.ico", "robots.txt"}


def pages() -> list[dict]:
    """The `browse:` search pages, validated: [{name, url}, ...]."""
    path = core.DATA / "companies.yaml"
    data = core.load_yaml(path if path.exists() else core.REPO_DATA / "companies.yaml", default={})
    out = []
    for i, p in enumerate((data or {}).get("browse") or []):
        name, url = str((p or {}).get("name", "")).strip().lower(), str((p or {}).get("url", "")).strip()
        if not NAME_RE.fullmatch(name) or not re.fullmatch(r"https://\S+", url):
            raise core.JobbotError(f"browse entry {i + 1} needs a short lowercase name and an https:// url")
        out.append({"name": name, "url": url})
    return out


def board_links(text: str) -> dict[tuple[str, str], dict]:
    """{(ats, slug): {ats, slug, region, links}} for every ATS board linked in text."""
    found: dict[tuple[str, str], dict] = {}
    for m in BOARD_RE.finditer(unquote(text.replace("&amp;", "&"))):
        ats = "greenhouse" if m["gh"] else "lever" if m["lever"] else "ashby"
        slug = (m["gh"] or m["lever"] or m["ashby"]).rstrip(".")
        if slug.lower() in NOT_SLUGS:
            continue
        b = found.setdefault((ats, slug.lower()), {"ats": ats, "slug": slug, "links": 0,
                                                   "region": "eu" if m["eu"] else "us"})
        b["links"] += 1
    return found


def suggest(text: str, targets: dict) -> list[dict]:
    """Boards linked in text that companies.yaml does not poll, checked against the live API.
    A board that cannot be read is reported with `error`, never added silently."""
    configured = {(str(c.get("ats")), str(c.get("slug")).lower()) for c in core.load_companies()}
    out = []
    for key, b in board_links(text).items():
        if key in configured:
            continue
        b = dict(b, open=0, matching=0, name=b["slug"], error=None)
        try:
            jobs = discover.fetch_board(b["ats"], b["slug"], b["region"])
        except (httpx.HTTPError, core.JobbotError, ValueError, KeyError, TypeError) as e:
            b["error"] = type(e).__name__
            out.append(b)
            continue
        b["open"] = len(jobs)
        b["name"] = next((j["company"] for j in jobs if j.get("company") not in (None, "", b["slug"])), b["slug"])
        b["matching"] = sum(discover.matches_targets(j, targets)[0] for j in jobs)
        out.append(b)
    return sorted(out, key=lambda b: (bool(b["error"]), -b["matching"], -b["open"], b["slug"].casefold()))


def job_page_links(text: str) -> dict[str, dict]:
    """{canonical url: {site, url, title}} for Dice/LinkedIn/Indeed/Workday job links in an
    alert email. The title is the link text when the email gives one; nothing is fetched."""
    text = text.replace("&amp;", "&")
    titles: dict[str, str] = {}
    for href, inner in ANCHOR_RE.findall(text):
        label = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", inner)).split())[:120]
        if len(label) > 3 and not GENERIC_TEXT.match(label):
            titles.setdefault(html.unescape(href), label)
    out: dict[str, dict] = {}
    for site, (pattern, canonical) in JOB_PAGES.items():
        for m in pattern.finditer(text):
            url = canonical.format(m.group(1))
            title = next((t for h, t in titles.items() if h.startswith(m.group(0))), "")
            if url not in out or (title and not out[url]["title"]):
                out[url] = {"site": site, "url": url, "title": title}
    return out


def alert_queue_paths():
    folder = core.OUT / "alerts"
    return folder / "needs_description.md", folder / "needs_description.json"


def _tracked_urls(conn) -> set[str]:
    return {r["url"] for r in conn.execute("SELECT url FROM jobs WHERE url IS NOT NULL")}


def alert_queue(conn) -> list[dict]:
    """Queued alert links that are still not tracked."""
    _, js = alert_queue_paths()
    try:
        items = json.loads(js.read_text()) if js.exists() else []
    except ValueError:
        return []
    tracked = _tracked_urls(conn)
    return [i for i in items if isinstance(i, dict) and i.get("url") and i["url"] not in tracked]


def queue_alert_links(conn, bodies: list[str]) -> int:
    """Add new job-page links from alert emails to the paste queue; drop links now tracked
    or first seen over ALERT_QUEUE_DAYS ago. Returns how many links are new."""
    today = core.today()
    oldest = (date.fromisoformat(today) - timedelta(days=ALERT_QUEUE_DAYS)).isoformat()
    items = {i["url"]: i for i in alert_queue(conn) if (i.get("first_seen") or today) >= oldest}
    tracked, new = _tracked_urls(conn), 0
    for body in bodies:
        for url, link in job_page_links(body).items():
            if url in tracked:
                continue
            if url not in items:
                items[url] = link | {"first_seen": today}
                new += 1
            elif link["title"] and not items[url].get("title"):
                items[url]["title"] = link["title"]
    md, js = alert_queue_paths()
    if not items:
        md.unlink(missing_ok=True)
        js.unlink(missing_ok=True)
        return 0
    md.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(items.values(), key=lambda i: (i["first_seen"], i["site"], i["url"]), reverse=True)
    js.write_text(json.dumps(ordered, indent=1))
    lines = ["# Alert-email jobs on sites jobbot does not fetch", "",
             "Open each link in your browser, save the description to a file, then run",
             "`python jobbot.py add-jd JD.txt --company C --title T --url URL`.", ""]
    lines += [f"- {i['first_seen']} · {i['site']} · {i['title'] or 'untitled'} <{i['url']}>" for i in ordered]
    md.write_text("\n".join(lines) + "\n")
    return new


def reminder(conn) -> str:
    """What daily discovery cannot cover: browse pages and queued alert links."""
    try:
        names = [p["name"] for p in pages()]
    except core.JobbotError as e:
        return f"browse pages: {e}"
    queued = len(alert_queue(conn))
    parts = []
    if names:
        parts.append(f"{len(names)} job-site search(es) not checked by jobbot ({', '.join(names)}): "
                     "ask a browser-capable assistant to run playbook job-board-search")
    if queued:
        parts.append(f"{queued} alert-email job link(s) waiting to be pasted: {alert_queue_paths()[0]}")
    return "\n".join(parts)
