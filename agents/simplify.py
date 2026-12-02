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

Closures: a tracked job is closed when Simplify marks its listing inactive, when a job
added from Simplify drops off every list (only if all lists downloaded), or when its
Greenhouse/Lever/Ashby posting is gone (rechecked every `verify_days`, default 3).
Postings on those three ATSs are always rechecked before a list-based closure.
Jobs you already applied to stay applied; they only become inactive.
Plain software: no AI.
"""
from __future__ import annotations

import json
import re
import shlex
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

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


TRACKING = re.compile(r"^(utm_\w+|ref|refs|referrer|source|src|gh_src|lever-source|lever-origin|trk|"
                      r"fbclid|gclid|mc_\w+|_hsenc|_hsmi)$", re.I)


def clean_url(url: str) -> str:
    """Drop tracking parameters so URLs compare equal across runs; keep identifying ones
    (?gh_jid=, ?jobId=, ?pid=), which are often the only thing naming the posting."""
    parts = urlsplit(url)
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.match(k))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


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


def _known_urls(conn) -> set:
    """Tracked postings. An automatically closed ATS posting is not 'known', so a listing
    that comes back is fetched again and reopens the job."""
    known = set()
    for row in conn.execute("SELECT id, url, active FROM jobs WHERE url IS NOT NULL"):
        if discover.parse_ats_url(row["url"]) and not row["active"] and discover.may_reopen(conn, row["id"]):
            continue
        known.add(_key(row["url"]))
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


def queue_paths():
    folder = core.OUT / "simplify"
    return folder / "needs_description.md", folder / "needs_description.json"


def write_queue(manual: list[dict]) -> None:
    """The postings to paste (or for an assistant to open and add). An empty run clears
    the queue, so it never lists jobs that were added or have closed since."""
    md, js = queue_paths()
    if not manual:
        md.unlink(missing_ok=True)
        js.unlink(missing_ok=True)
        return
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(_needs_description(manual))
    js.write_text(json.dumps([{k: j.get(k) for k in ("company", "title", "location", "url", "posted_at",
                                                    "sponsorship")} for j in manual], indent=1))


def queue(conn) -> list[dict]:
    """Queued postings that are still not tracked."""
    _, js = queue_paths()
    try:
        items = json.loads(js.read_text()) if js.exists() else []
    except ValueError:
        return []
    known = _known_urls(conn)
    return [i for i in items if isinstance(i, dict) and i.get("url") and _key(i["url"]) not in known]


def _key(url: str):
    return discover.posting_key(url) or clean_url(url)


def _still_live(conn, row, errors: list[str] | None = None, *, min_pay: int = 0) -> bool | None:
    """True/False from the ATS; None when it cannot be checked (not an ATS URL, or an error)."""
    if not discover.parse_ats_url(row["url"] or ""):
        # A career-site link to an ATS posting (?gh_jid=) cannot be fetched, but its board
        # poll closes it when it goes; never close it on the list's word alone.
        return True if discover.posting_key(row["url"] or "") else None
    try:
        live = discover.fetch_by_url(row['url'])
        if live:
            discover.refresh_posting(conn, row, live, min_pay=min_pay)
    except (httpx.HTTPError, core.JobbotError, ValueError, TypeError, KeyError) as e:
        if errors is not None:
            errors.append("Simplify posting recheck")
        core.warn(f"Simplify recheck skipped ({type(e).__name__}): {row['url']}")
        return True                      # unknown: never close on an error
    if live is not None and not live:
        conn.execute("UPDATE jobs SET last_verified=? WHERE id=?", (core.now(), row["id"]))
        conn.commit()
    return live is not None


def reconcile(conn, open_keys: set, closed_keys: set, complete: bool, dry_run: bool = False,
              errors: list[str] | None = None, *, min_pay: int = 0) -> list[str]:
    """Close tracked jobs whose Simplify listing closed or (if `complete`) disappeared.
    Greenhouse/Lever/Ashby postings are rechecked first: Simplify's word alone never
    closes a posting that is still live. Other hosts cannot be checked, so the list decides."""
    closed = []
    for row in conn.execute("SELECT * FROM jobs WHERE active=1 AND url IS NOT NULL").fetchall():
        key = _key(row["url"])
        if key in open_keys:
            continue
        if key in closed_keys:
            reason = "Simplify lists the posting as closed"
        elif row["source"] == "simplify" and complete:
            reason = "no longer on any Simplify list"
        else:
            continue
        if dry_run:
            closed.append(row["id"])
            continue
        live = _still_live(conn, row, errors, min_pay=min_pay)
        if live:
            continue
        discover.close_posting(conn, row["id"], reason + ("; posting gone from its ATS" if live is False else ""))
        closed.append(row["id"])
    return closed


def verify_postings(conn, days: float = 3, limit: int = 50,
                    errors: list[str] | None = None, *, min_pay: int = 0) -> list[str]:
    """Recheck open Simplify jobs on their ATS; close the ones that return nothing."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = conn.execute("SELECT * FROM jobs WHERE source='simplify' AND active=1 "
                        "AND (last_verified IS NULL OR last_verified < ?) ORDER BY last_verified LIMIT ?",
                        (cutoff, limit)).fetchall()
    closed = []
    for row in rows:
        if _still_live(conn, row, errors, min_pay=min_pay) is False:
            discover.close_posting(conn, row["id"], "posting no longer live on its ATS")
            closed.append(row["id"])
    return closed


def run(conn, targets: dict, min_pay: int = 0, cfg: dict | None = None, dry_run: bool = False) -> dict:
    cfg = cfg if cfg is not None else config()
    if not cfg:
        return {"new_ids": [], "matched": 0, "manual": 0, "closed": []}
    known = _known_urls(conn)
    new_ids, manual, matched = [], [], 0
    open_keys: set = set()
    closed_keys: set = set()
    complete = True
    errors = []
    for name in cfg["lists"]:
        repo = repo_for(name)
        try:
            listings = fetch_listings(repo)
        except (httpx.HTTPError, core.JobbotError, ValueError) as e:
            core.warn(f"Simplify list {repo} skipped: {e}")
            complete = False
            errors.append("Simplify list")
            continue
        for item in listings:
            if isinstance(item, dict) and item.get("url"):
                (open_keys if item.get("active") else closed_keys).add(_key(str(item["url"])))
        for job in candidates(listings, targets, cfg):
            parsed = discover.parse_ats_url(job["url"])
            if _key(job["url"]) in known:
                continue
            known.add(_key(job["url"]))
            matched += 1
            if not parsed:
                manual.append(job)
                continue
            if dry_run:
                continue
            try:
                full = discover.fetch_by_url(job["url"])
            except (httpx.HTTPError, core.JobbotError, ValueError, TypeError, KeyError) as e:
                errors.append("Simplify posting")
                core.warn(f"Simplify posting skipped ({type(e).__name__}): {job['url']}")
                continue
            if full is None:
                continue                       # closed since the list was updated
            full |= {"company": job["company"], "source": "simplify",
                     "posted_at": full.get("posted_at") or job["posted_at"]}
            new_ids += discover.upsert_jobs(conn, [full], targets, min_pay=min_pay)
    closed = (reconcile(conn, open_keys, closed_keys, complete, dry_run, errors, min_pay=min_pay)
              if open_keys or closed_keys else [])
    if not dry_run:
        closed += verify_postings(conn, float(cfg.get("verify_days", 3)), errors=errors, min_pay=min_pay)
    path = core.OUT / "simplify" / "needs_description.md"
    if not dry_run:
        write_queue(manual)
    return {"new_ids": new_ids, "matched": matched, "manual": len(manual),
            "manual_path": path if manual else None, "closed": closed, "errors": errors}


def suggest_boards(conn, targets: dict, cfg: dict | None = None) -> list[dict]:
    """Greenhouse, Lever and Ashby boards that post on the Simplify lists but are not in
    companies.yaml, with how many open listings (and target matches) each has.
    Polling a board gets every posting, not only the ones Simplify lists. A configured
    company posting from a different board (`moved_from`) usually changed ATS: its old
    entry polls an empty or stale board."""
    cfg = cfg if cfg is not None else config()
    companies = core.load_companies()
    configured = {(str(c.get("ats")), str(c.get("slug")).lower()) for c in companies}
    by_name = {discover.company_key(str(c.get("name") or "")): c for c in companies if c.get("name")}
    tracked: dict = {}
    for row in conn.execute("SELECT url, company FROM jobs WHERE url IS NOT NULL"):
        p = discover.parse_ats_url(row["url"])
        if p:
            tracked.setdefault((p[0], p[1].lower()), 0)
            tracked[(p[0], p[1].lower())] += 1
    boards: dict[tuple, dict] = {}
    for name in (cfg or {}).get("lists", []):
        repo = repo_for(name)
        try:
            listings = fetch_listings(repo)
        except (httpx.HTTPError, core.JobbotError, ValueError) as e:
            core.warn(f"Simplify list {repo} skipped: {e}")
            continue
        matches = {j["url"] for j in candidates(listings, targets, {**cfg, "max_age_days": None})}
        for item in listings:
            if not (isinstance(item, dict) and item.get("active") and item.get("url")):
                continue
            p = discover.parse_ats_url(str(item["url"]))
            if not p or (p[0], p[1].lower()) in configured:
                continue
            b = boards.setdefault((p[0], p[1].lower()), {
                "ats": p[0], "slug": p[1], "names": {}, "open": 0, "matching": 0, "latest": 0,
                "region": discover._region(str(item["url"]))})
            company = str(item.get("company_name") or p[1]).strip()
            b["names"][company] = b["names"].get(company, 0) + 1
            b["open"] += 1
            b["matching"] += clean_url(str(item["url"])) in matches
            b["latest"] = max(b["latest"], item.get("date_posted") or 0)
    out = []
    for key, b in boards.items():
        name = max(b["names"], key=b["names"].get)
        same = by_name.get(discover.company_key(name))
        out.append({"name": name, "ats": b["ats"], "slug": b["slug"], "region": b["region"],
                    "moved_from": f"{same.get('ats')}/{same.get('slug')}" if same else None,
                    "open": b["open"], "matching": b["matching"], "tracked": tracked.get(key, 0),
                    "latest": datetime.fromtimestamp(b["latest"], timezone.utc).date().isoformat()
                    if b["latest"] else None})
    return sorted(out, key=lambda b: (not b["moved_from"], -b["matching"], -b["tracked"], -b["open"],
                                      b["name"].casefold()))


def board_yaml(b: dict) -> str:
    region = ", region: eu" if b["region"] == "eu" else ""
    return f'  - {{name: {json.dumps(b["name"])}, ats: {b["ats"]}, slug: {b["slug"]}{region}}}'

