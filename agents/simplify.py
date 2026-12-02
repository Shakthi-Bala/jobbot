"""SimplifyJobs GitHub lists (new-grad and internship postings) as a discovery source.

Configure in data/companies.yaml:

    simplify:
      lists: [new_grad, internships]     # or "Owner/Repo" for another list in the same format
      max_age_days: 21                   # ignore older postings
      categories: [AI/ML/Data, Software, Hardware]   # optional

Listings pass your target filters (titles, keywords, locations) first. Greenhouse, Lever
and Ashby links are fetched in full and enter the tracker like any board posting. Other
links (Workday, company sites) carry no description we may fetch, so they are written to
out/simplify/needs_description.md for you to paste with `add-jd`. Nothing is guessed.
Plain software: no AI.
"""
from __future__ import annotations

import json
import shlex
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx

from . import core, discover

LISTS = {
    "new_grad": "SimplifyJobs/New-Grad-Positions",
    "internships": "SimplifyJobs/Summer2026-Internships",   # GitHub redirects the yearly rename
}
RAW = "https://raw.githubusercontent.com/{repo}/dev/.github/scripts/listings.json"


def config() -> dict:
    path = core.DATA / "companies.yaml"
    data = core.load_yaml(path if path.exists() else core.REPO_DATA / "companies.yaml", default={})
    cfg = (data or {}).get("simplify") or {}
    return cfg if cfg.get("lists") else {}


def repo_for(name: str) -> str:
    repo = LISTS.get(name, name)
    if repo.count("/") != 1:
        raise core.JobbotError(f"Unknown Simplify list {name!r} (use new_grad, internships or Owner/Repo)")
    return repo


def _cache(repo: str):
    folder = core.OUT / "simplify"
    return folder / f"{repo.replace('/', '__')}.json", folder / f"{repo.replace('/', '__')}.etag"


def fetch_listings(repo: str) -> list[dict]:
    """The list's JSON, re-downloaded only when GitHub reports a change."""
    body, etag = _cache(repo)
    headers = dict(discover.UA)
    if body.exists() and etag.exists():
        headers["If-None-Match"] = etag.read_text().strip()
    r = httpx.get(RAW.format(repo=repo), headers=headers, timeout=discover.TIMEOUT, follow_redirects=True)
    if r.status_code == 304:
        return json.loads(body.read_text())
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        raise core.JobbotError(f"{repo}: unexpected listings format")
    body.parent.mkdir(parents=True, exist_ok=True)
    body.write_text(r.text)
    if r.headers.get("etag"):
        etag.write_text(r.headers["etag"])
    return data


def clean_url(url: str) -> str:
    """Drop Simplify's tracking query so URLs compare equal across runs."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def candidates(listings: list[dict], targets: dict, cfg: dict, now: float | None = None) -> list[dict]:
    """Open, visible, recent listings that pass the target filters, newest first."""
    now = now or datetime.now(timezone.utc).timestamp()
    max_age = cfg.get("max_age_days")
    categories = {c.casefold() for c in cfg.get("categories") or []}
    found = []
    for item in listings:
        if not (item.get("active") and item.get("is_visible", True) and item.get("url") and item.get("title")):
            continue
        posted = item.get("date_posted") or 0
        if max_age and now - posted > max_age * 86400:
            continue
        if categories and str(item.get("category", "")).casefold() not in categories:
            continue
        job = {"company": str(item.get("company_name") or "").strip(), "title": str(item["title"]).strip(),
               "location": "; ".join(item.get("locations") or []), "url": clean_url(item["url"]),
               "posted_at": datetime.fromtimestamp(posted, timezone.utc).date().isoformat() if posted else None,
               "sponsorship": item.get("sponsorship") or "", "terms": item.get("terms") or []}
        if job["company"] and discover.matches_targets(job, targets)[0]:
            found.append(job)
    return sorted(found, key=lambda j: j["posted_at"] or "", reverse=True)


def _known_urls(conn) -> set[str]:
    known = set()
    for row in conn.execute("SELECT url FROM jobs WHERE url IS NOT NULL"):
        parsed = discover.parse_ats_url(row["url"])
        known.add(parsed if parsed else clean_url(row["url"]))
    return known


def _needs_description(jobs: list[dict]) -> str:
    lines = ["# Simplify listings without a fetchable description", "",
             "These passed your filters but are hosted where jobbot does not fetch postings.",
             "Open the link, save the description to a file, then run the command shown.", ""]
    for j in jobs:
        note = f" · Simplify: {j['sponsorship']}" if j["sponsorship"] not in ("", "Other") else ""
        lines += [f"## {j['company']} — {j['title']}",
                  f"{j['location'] or 'location not listed'} · posted {j['posted_at'] or 'unknown'}{note}",
                  f"<{j['url']}>", "",
                  "    python jobbot.py add-jd JD.txt " + " ".join(
                      f"--{k} {shlex.quote(v)}" for k, v in (
                          ("company", j["company"]), ("title", j["title"]), ("url", j["url"]))), ""]
    return "\n".join(lines)


def run(conn, targets: dict, min_pay: int = 0, cfg: dict | None = None, dry_run: bool = False) -> dict:
    cfg = cfg if cfg is not None else config()
    if not cfg:
        return {"new_ids": [], "matched": 0, "manual": 0}
    known = _known_urls(conn)
    new_ids, manual, matched = [], [], 0
    for name in cfg["lists"]:
        repo = repo_for(name)
        try:
            listings = fetch_listings(repo)
        except (httpx.HTTPError, ValueError) as e:
            core.warn(f"Simplify list {repo} skipped: {e}")
            continue
        for job in candidates(listings, targets, cfg):
            parsed = discover.parse_ats_url(job["url"])
            if (parsed or job["url"]) in known:
                continue
            known.add(parsed or job["url"])
            matched += 1
            if not parsed:
                manual.append(job)
                continue
            if dry_run:
                continue
            try:
                full = discover.fetch_by_url(job["url"])
            except (httpx.HTTPError, core.JobbotError, ValueError, TypeError, KeyError) as e:
                core.warn(f"Simplify posting skipped ({type(e).__name__}): {job['url']}")
                continue
            if full is None:
                continue                       # closed since the list was updated
            full |= {"company": job["company"], "source": "simplify",
                     "posted_at": full.get("posted_at") or job["posted_at"]}
            new_ids += discover.upsert_jobs(conn, [full], targets, min_pay=min_pay)
    path = core.OUT / "simplify" / "needs_description.md"
    if manual and not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_needs_description(manual))
    return {"new_ids": new_ids, "matched": matched, "manual": len(manual),
            "manual_path": path if manual else None}
