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

    browse:
      - {name: dice, url: "https://www.dice.com/jobs?q=entry+level+robotics+engineer"}

Plain software: no AI, no requests to the aggregator sites.
"""
from __future__ import annotations

import re
from urllib.parse import unquote

import httpx

from . import core, discover

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
# A board root or posting on one of the three public ATSs. Paths after the slug are ignored.
BOARD_RE = re.compile(
    r"https?://(?:(?:boards|job-boards)(?P<eu>\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?(?P<gh>[\w-]+)"
    r"|jobs\.lever\.co/(?P<lever>[\w.-]+)"
    r"|jobs\.ashbyhq\.com/(?P<ashby>[\w.%-]+))", re.I)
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
