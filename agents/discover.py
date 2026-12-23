"""Discovery agent: poll public ATS boards, alert emails and web search; store new roles.

Plain software except the requirements parse (one cheap LLM call per *new* posting).
Re-running is safe: jobs are keyed by hash(company, title, location).
"""
from __future__ import annotations

import base64
import html
import re
from datetime import datetime, timezone
from typing import Iterable, Literal
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from rapidfuzz import fuzz

from . import core
from .schemas import ParsedPosting

UA = {"User-Agent": "jobbot/1.0 (personal job search; human-in-the-loop)"}
TIMEOUT = httpx.Timeout(30.0)

ATS_URL_PATTERNS = {
    "greenhouse": re.compile(
        r"https?://(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?"
        r"([\w-]+)/jobs/(\d+)"),
    "lever": re.compile(r"https?://jobs\.lever\.co/([\w.-]+)/([0-9a-f-]{36})"),
    "ashby": re.compile(r"https?://jobs\.ashbyhq\.com/([\w.%-]+)/([0-9a-f-]{36})"),
}
ATS_DOMAINS = ["boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co",
               "jobs.ashbyhq.com"]
HIDDEN_STYLE_RE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|"
    r"color\s*:\s*(?:#fff\b|#ffffff\b|white\b|rgb\(\s*255\s*,\s*255\s*,\s*255\s*\))",
    re.I)


# ------------------------------------------------------------ fetchers

def _get(url: str, **params) -> httpx.Response:
    r = httpx.get(url, params=params or None, headers=UA, timeout=TIMEOUT, follow_redirects=True)
    r.raise_for_status()
    return r


def html_to_text(raw_html: str) -> str:
    soup = BeautifulSoup(raw_html or "", "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = soup.get_text("\n")
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def hidden_text_flags(raw_html: str) -> list[str]:
    """Text styled to be invisible to a human reader, a common injection trick."""
    flags = []
    soup = BeautifulSoup(raw_html or "", "html.parser")
    for el in soup.find_all(style=HIDDEN_STYLE_RE):
        text = el.get_text(" ", strip=True)
        if text:
            flags.append(f"hidden text: {text[:200]}")
    return flags


def _pay(lo, hi, text: str | None, source: str | None) -> dict:
    listed = lo is not None or hi is not None
    return {"comp_min": int(lo) if lo is not None else None,
            "comp_max": int(hi) if hi is not None else None,
            "comp_currency": "USD" if listed else None, "comp_text": text or None,
            "comp_source": source if listed else None}


def _pay_from_text(text: str, currency_hint: str = 'USD') -> dict:
    found = core.parse_pay_text(text, default_currency=currency_hint)
    if not found:
        return _pay(None, None, None, None)
    return _pay(*found, f"${found[0]:,} - ${found[1]:,} (from posting text)", "text")


def _board_pay(lo, hi, interval, label, posting):
    """Reject impossible/placeholder board ranges before preferring them to prose."""
    import math
    valid = lambda v: type(v) in (int, float) and math.isfinite(v)
    if not valid(hi) or hi < 0 or (lo is not None and (not valid(lo) or lo < 0 or lo > hi)):
        return _pay_from_text(posting)
    interval = (interval or '').lower()
    mult = (core.HOURS_PER_YEAR if 'hour' in interval else 12 if 'month' in interval
            else 52 if 'week' in interval else 260 if 'day' in interval or 'daily' in interval else 1)
    return _pay(lo * mult if lo is not None else None, hi * mult, label, 'ats')


def _greenhouse_job(slug: str, j: dict, region: str = "us") -> dict:
    content = html.unescape(j.get("content") or "")
    text = html_to_text(content)
    return _pay_from_text(text) | {
        "company": j.get("company_name") or slug, "title": j["title"],
        "location": (j.get("location") or {}).get("name", ""),
        # One internal requisition can have several separately published postings.
        "req_id": str(j["id"]),
        # Branded career-page URLs cannot be re-fetched by our ATS adapter.
        # Keep the public board identity available to packet/checks.
        "url": f"https://job-boards{'.eu' if region == 'eu' else ''}.greenhouse.io/{slug}/jobs/{j['id']}",
        "source": "greenhouse",
        "posted_at": j.get("first_published") or j.get("updated_at"),
        "raw_text": text, "raw_html": content,
    }


def _lever_job(slug: str, j: dict) -> dict:
    parts = [j.get("descriptionPlain") or ""]
    raw_html = j.get("description") or ""
    for lst in j.get("lists", []):
        parts.append(lst.get("text", ""))
        parts.append(html_to_text(lst.get("content", "")))
        raw_html += lst.get("content", "")
    parts.append(j.get("additionalPlain") or "")
    created = j.get("createdAt")
    raw_text = "\n\n".join(p for p in parts if p).strip()
    sr = j.get("salaryRange") or {}
    if sr.get("max") is not None and sr.get("currency", "USD") == "USD":
        pay = _board_pay(sr.get('min'), sr['max'], sr.get('interval'),
                         f"{sr.get('min')}-{sr['max']} {sr.get('interval', '')}", raw_text)
    else:
        pay = _pay_from_text(raw_text, currency_hint=sr.get('currency') or 'USD')
    return pay | {
        "company": slug, "title": j["text"],
        "location": (j.get("categories") or {}).get("location", ""),
        "req_id": j["id"], "url": j.get("hostedUrl"), "source": "lever",
        "posted_at": datetime.fromtimestamp(created / 1000, timezone.utc).date().isoformat()
        if created else None,
        "raw_text": raw_text, "raw_html": raw_html,
    }


def _ashby_job(slug: str, j: dict) -> dict:
    raw_html = j.get("descriptionHtml") or ""
    raw_text = j.get("descriptionPlain") or html_to_text(raw_html)
    comp = j.get("compensation") or {}
    salary = [c for c in comp.get("summaryComponents", [])
              if c.get("compensationType") == "Salary" and c.get("maxValue") is not None
              and (c.get("currencyCode") or "USD") == "USD"]
    if salary:
        c = salary[0]
        pay = _board_pay(c.get('minValue'), c['maxValue'], c.get('interval'),
                         comp.get('compensationTierSummary'), raw_text)
    else:
        currency_hint = next((c.get('currencyCode') for c in comp.get('summaryComponents', [])
                              if c.get('compensationType') == 'Salary' and c.get('currencyCode')), 'USD')
        pay = _pay_from_text(raw_text, currency_hint=currency_hint)
    return pay | {
        "company": slug, "title": j["title"], "location": j.get("location", ""),
        "req_id": j["id"], "url": j.get("jobUrl"), "source": "ashby",
        "posted_at": (j.get("publishedAt") or "")[:10] or None,
        "raw_text": raw_text, "raw_html": raw_html,
    }


def _greenhouse_api(region: str) -> str:
    if region not in ('us', 'eu'):
        raise core.JobbotError('Greenhouse region must be us or eu')
    return 'https://boards-api' + ('.eu' if region == 'eu' else '') + '.greenhouse.io'


def _region(url: str) -> str:
    return 'eu' if (urlsplit(url).hostname or '').endswith('.eu.greenhouse.io') else 'us'


def fetch_board(ats: str, slug: str, region: str = 'us') -> list[dict]:
    if ats == "greenhouse":
        data = _get(f"{_greenhouse_api(region)}/v1/boards/{slug}/jobs", content="true").json()
        return [_greenhouse_job(slug, j, region) for j in data.get("jobs", [])]
    if ats == "lever":
        data = _get(f"https://api.lever.co/v0/postings/{slug}", mode="json").json()
        return [_lever_job(slug, j) for j in data]
    if ats == "ashby":
        data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                    includeCompensation="true").json()
        return [_ashby_job(slug, j) for j in data.get("jobs", []) if j.get("isListed", True)]
    raise core.JobbotError(f"Unsupported ATS {ats!r} (use greenhouse, lever or ashby)")


def parse_ats_url(url: str) -> tuple[str, str, str] | None:
    for ats, pattern in ATS_URL_PATTERNS.items():
        m = pattern.match(url)
        if m:
            return ats, m.group(1), m.group(2)
    return None


def posting_key(url: str) -> tuple[str, str] | None:
    """The public posting a URL names, however it is linked: ('greenhouse', '7309064') for
    boards.greenhouse.io/acme/jobs/7309064 and for a career site's ?gh_jid=7309064."""
    p = parse_ats_url(url or "")
    if p:
        return (p[0], p[2])
    m = re.search(r"[?&]gh_jid=(\d+)", url or "")
    return ("greenhouse", m.group(1)) if m else None


def fetch_by_url(url: str) -> dict | None:
    """Fetch one live posting from its public ATS URL. None if it's gone.

    Used by discovery (alert emails, web search) and by checks/req_match.py.
    """
    parsed = parse_ats_url(url)
    if not parsed:
        return None
    ats, slug, job_id = parsed
    try:
        if ats == "greenhouse":
            region = _region(url)
            j = _get(f"{_greenhouse_api(region)}/v1/boards/{slug}/jobs/{job_id}").json()
            return _greenhouse_job(slug, j, region)
        if ats == "lever":
            j = _get(f"https://api.lever.co/v0/postings/{slug}/{job_id}").json()
            return _lever_job(slug, j)
        if ats == "ashby":
            for job in fetch_board("ashby", slug):
                if job["req_id"] == job_id:
                    return job
            if ashby_posting_gone(slug, job_id):
                return None
            raise core.JobbotError('Ashby posting is absent from the list but closure is unconfirmed')
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (404, 410):
            if ats != 'ashby' or ashby_posting_gone(slug, job_id):
                return None
            raise core.JobbotError('Ashby board unavailable; posting closure is unconfirmed') from e
        raise
    return None


def ashby_posting_gone(slug: str, job_id: str) -> bool:
    """Only an exact hosted-page 404/410, not absence from a partial Ashby list."""
    response = httpx.get(f'https://jobs.ashbyhq.com/{slug}/{job_id}', headers=UA, timeout=TIMEOUT)
    if response.status_code in (404, 410):
        return True
    if not response.is_redirect:
        response.raise_for_status()
    return False


# ------------------------------------------------------------- filters

def _has_word(phrase: str, text: str) -> bool:
    """Whole-word match, so 'RL' doesn't match 'world' and 'Intern' doesn't match 'Internal'."""
    return re.search(rf"(?<![\w]){re.escape(phrase.lower())}(?![\w])", text) is not None


def matches_targets(job: dict, targets: dict) -> tuple[bool, str]:
    title = job["title"].lower()
    for kw in targets.get("exclude_keywords", []):
        if _has_word(kw, title):
            return False, f"title contains excluded keyword {kw!r}"
    titles = targets.get("titles", [])
    includes = targets.get("include_keywords", [])
    norm_title = core.normalize(title)  # strip punctuation: "Engineer," must match "Engineer"
    # token_sort, not token_set: extra words count against the match, so
    # "Mechanical Engineer, Robotics" no longer matches "Robotics Engineer".
    seniority = r'\b(?:new grad(?:uate)?|early career|entry level|junior|jr|senior|sr|staff|principal|lead|iii|ii|iv)\b'
    base_title = ' '.join(re.sub(seniority, '', norm_title).split())
    title_hit = any(fuzz.token_sort_ratio(core.normalize(t), norm_title) >= 85
                    or fuzz.token_sort_ratio(core.normalize(t), base_title) >= 85 for t in titles)
    kw_hit = any(_has_word(k, title) for k in includes)
    if titles and not (title_hit or kw_hit):
        return False, "title does not match any target title or keyword"
    locations = targets.get("locations", [])
    if locations and job.get("location"):
        if not any(location_matches(job["location"], wanted) for wanted in locations):
            return False, f"location {job['location']!r} not in targets"
    return True, "matches targets"


US_STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california",
    "co": "colorado", "ct": "connecticut", "de": "delaware", "dc": "district of columbia",
    "fl": "florida", "ga": "georgia", "hi": "hawaii", "id": "idaho", "il": "illinois",
    "in": "indiana", "ia": "iowa", "ks": "kansas", "ky": "kentucky", "la": "louisiana",
    "me": "maine", "md": "maryland", "ma": "massachusetts", "mi": "michigan", "mn": "minnesota",
    "ms": "mississippi", "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada",
    "nh": "new hampshire", "nj": "new jersey", "nm": "new mexico", "ny": "new york",
    "nc": "north carolina", "nd": "north dakota", "oh": "ohio", "ok": "oklahoma", "or": "oregon",
    "pa": "pennsylvania", "ri": "rhode island", "sc": "south carolina", "sd": "south dakota",
    "tn": "tennessee", "tx": "texas", "ut": "utah", "vt": "vermont", "va": "virginia",
    "wa": "washington", "wv": "west virginia", "wi": "wisconsin", "wy": "wyoming",
}
US_WORDS = {"us", "usa", "united states", "united states of america", "us only"}


def _place(text: str) -> str:
    """'U.S.' -> 'us', ' - Texas ' -> 'texas'."""
    text = re.sub(r"[()\-:]", " ", text.lower().replace(".", ""))
    return " ".join(text.replace(" in ", " ").split()).removeprefix("in ")


def _among(place: str, allowed: set[str]) -> bool:
    return any(place == a or place.startswith(a + " ") for a in allowed)


def location_matches(location: str, wanted: str) -> bool:
    """Is one target location ('Boston, MA', 'Remote US') among a posting's locations?

    A city counts unless the posting places it in another state or country, so
    'Cambridge, MA' does not match 'Cambridge, UK'; 'Remote US' does not match 'Remote in Canada'.
    """
    loc, wanted = location.lower(), wanted.strip().lower()
    if "remote" in wanted:
        qualifier = _place(wanted.replace("remote", ""))
        for m in re.finditer(r"\bremote\b([^;|,]*)", loc):
            rest = _place(m.group(1))
            if not qualifier or not rest or _among(rest, US_WORDS if qualifier in US_WORDS else {qualifier}):
                return True
        return False
    city, _, state = (part.strip() for part in wanted.partition(","))
    if not city:
        return False
    state = _place(state)
    allowed = {state, US_STATES.get(state, ""), *US_WORDS} - {""}
    for m in re.finditer(rf"(?<![\w]){re.escape(city)}(?![\w])", loc):
        after = re.match(r"\s*,\s*([^,;|&()/]+?)(?=\s*(?:[,;|&()/]|\bor\b|$))", loc[m.end():])
        if not state or not after or _among(_place(after.group(1)), allowed):
            return True
    return False


# --------------------------------------------------------------- parse

def parse_posting(job: dict) -> ParsedPosting:
    return core.llm_json(
        "discovery_parse",
        core.system_prompt("discover"),
        core.untrusted('job_metadata', core.dumps({k: job[k] for k in ('company', 'title', 'location')})) + '\n\n'
        + core.untrusted("posting", job["raw_text"]),
        ParsedPosting,
        max_tokens=4000,
    )


def verify_quotes(parsed: ParsedPosting, raw_text: str) -> list[str]:
    """Drop restrictions whose quote isn't verbatim in the posting. Returns dropped quotes."""
    kept = []
    dropped: list[str] = []
    for r in parsed.restrictions:
        r.quote = html.unescape(r.quote)
        if core.quote_in_text(r.quote, raw_text):
            kept.append(r)
        else:
            dropped.append(r.quote)
    parsed.restrictions = kept
    return dropped


# --------------------------------------------------------------- store

def apply_parse(conn, job_id: str, raw_text: str, parsed: ParsedPosting, raw_html: str,
                targets: dict) -> Literal['parsed', 'skip', 'stale']:
    """Store a parse result after rules-as-code, or report why it could not proceed."""
    for q in verify_quotes(parsed, raw_text):
        core.log_decision("discover", job_id, "dropped_restriction",
                          f"quote not found verbatim: {q[:120]}")
    data = parsed.model_dump()
    data["injection_flags"] = hidden_text_flags(raw_html)
    if parsed.injection_attempt:
        data["injection_flags"].append(f"model flagged: {parsed.injection_attempt}")
    updated = conn.execute("UPDATE jobs SET parsed_json=?, deadline=COALESCE(deadline, ?) "
                           "WHERE id=? AND raw_text IS ? AND active=1 AND parsed_json IS NULL",
                           (core.dumps(data), parsed.deadline, job_id, raw_text))
    if not updated.rowcount:
        conn.commit()
        return 'stale'
    max_years = targets.get("max_years_experience")
    if (max_years is not None and (parsed.min_years_experience or 0) > max_years
            and may_reopen(conn, job_id)):
        conn.execute("UPDATE jobs SET status='skipped' WHERE id=? AND status='discovered'", (job_id,))
        core.log_decision("discover", job_id, "excluded",
                          f"requires {parsed.min_years_experience}+ years")
        conn.commit()
        return 'skip'
    conn.commit()
    return 'parsed'


COMPANY_SUFFIXES = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "gmbh", "plc", "the"}


def company_key(name: str) -> str:
    """'Physical Intelligence, Inc.', 'physicalintelligence' -> 'physicalintelligence'."""
    words = core.normalize(name).split()
    return "".join(w for w in words if w not in COMPANY_SUFFIXES) or "".join(words)


def posting_id(conn, job: dict) -> str:
    """Preserve legacy IDs while distinguishing new requisitions.

    One public ATS posting is one job, whichever source found it and however it spelled
    the company (a board poll, Simplify and an alert email all land on the same row).
    """
    public = parse_ats_url(job.get("url") or "")
    key = posting_key(job.get("url") or "")
    req_id = str(job.get("req_id") or "").strip() or None
    if key:
        # Adopt the old row by its public URL when migrating away from shared
        # internal requisitions. Preserve its document/action foreign keys.
        for row in conn.execute("SELECT id, url, req_id FROM jobs WHERE url LIKE ? ORDER BY first_seen",
                                (f"%{key[1]}%",)):
            other_req = str(row["req_id"] or "").strip()
            if posting_key(row["url"] or "") == key and (
                    key[0] == "greenhouse" or not req_id or not other_req or other_req == req_id):
                return row["id"]
    if req_id:
        company = company_key(job["company"])
        row = next((r for r in conn.execute("SELECT id, url, company FROM jobs WHERE req_id=? "
                                            "ORDER BY first_seen", (req_id,))
                    if company_key(r["company"] or "") == company), None)
        other_public = parse_ats_url(row["url"] or "") if row else None
        if row and not (public and other_public and public != other_public):
            return row["id"]
    legacy = core.job_id_for(job["company"], job["title"], job.get("location", ""))
    row = conn.execute("SELECT req_id FROM jobs WHERE id=?", (legacy,)).fetchone()
    if row and (str(row["req_id"] or "").strip() or None) == req_id:
        return legacy
    return core.job_id_for(job["company"], job["title"], job.get("location", ""), req_id)


def may_reopen(conn, job_id: str) -> bool:
    """Only automatically reopen closures without a recorded human outcome."""
    return conn.execute("SELECT 1 FROM actions WHERE job_id=? AND action IN "
                        "('applied','responded','interview','rejected','offer','closed') LIMIT 1",
                        (job_id,)).fetchone() is None


def upsert_jobs(conn, jobs: Iterable[dict], targets: dict, parse: bool = True,
                min_pay: int | None = None, *, verified_id: str | None = None) -> list[str]:
    """Insert new matching jobs, refresh known ones. Returns new job IDs.

    In manual mode the requirements parse becomes a task; the job is stored with
    parsed_json NULL and fit.run() picks the parse up once Claude has answered.
    """
    new_ids = []
    for job in jobs:
        jid = verified_id or posting_id(conn, job)
        comp = pay_fields({field: job.get(field) for field in PAY_FIELDS})
        existing = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if existing:
            # Re-read under the writer lock so a dashboard action cannot be lost
            # between deciding the new stage and writing the refreshed posting.
            if not conn.in_transaction:
                conn.execute('BEGIN IMMEDIATE')
                existing = core.get_job(conn, jid)
            changed = " ".join((existing["raw_text"] or "").split()) != " ".join(job["raw_text"].split())
            if not any(field in job for field in PAY_FIELDS):
                comp = pay_fields(existing)  # partial refresh, not an explicit removal
            preserve_history = (not may_reopen(conn, jid) or existing['status'] in RECORDED[:-1])
            reopened = existing['status'] == 'closed' and not preserve_history
            prior = status_before_close(conn, jid) if reopened else None
            conn.execute(
                "UPDATE jobs SET last_verified=?, active=1, url=COALESCE(?, url), "
                "title=?, location=?, req_id=?, raw_text=?, raw_html=?, "
                "comp_min=?, comp_max=?, comp_currency=?, comp_text=?, comp_source=? WHERE id=?",
                (core.now(), job.get("url"), job["title"], job.get("location", ""), job.get("req_id"),
                 job["raw_text"], job.get("raw_html", ""), *comp, jid))
            if changed:
                conn.execute('UPDATE jobs SET parsed_json=NULL, deadline=? WHERE id=?', (job.get('deadline'), jid))
                if not preserve_history:
                    conn.execute('DELETE FROM fit WHERE job_id=?', (jid,))
                core.log_decision('discover', jid, 'posting_changed', 'requirements invalidated; ' +
                                  ('recorded fit retained' if preserve_history else 'fit invalidated'))
            if preserve_history:
                continue
            stage = existing['status'] if not reopened else prior or 'discovered'
            exclusion = core.salary_exclusion(comp[1], min_pay or 0)
            if core.manually_skipped(conn, jid) or stage == 'skipped':
                stage = 'skipped'  # includes legacy skips whose action was not stored
            elif exclusion:
                stage = 'below_salary_floor'
                if existing['status'] != stage or existing['comp_max'] != comp[1]:
                    core.log_decision('discover', jid, 'excluded', exclusion)
            elif changed or (min_pay is not None and stage == 'below_salary_floor'):
                stage = 'discovered'
            if stage != existing['status']:
                conn.execute('UPDATE jobs SET status=? WHERE id=?', (stage, jid))
            if stage == 'discovered' and (existing['status'] == 'below_salary_floor' or reopened):
                conn.execute('DELETE FROM fit WHERE job_id=?', (jid,))
            if reopened:
                core.log_decision('discover', jid, 'reopened', f'posting is live again; back to {stage}')
            continue
        ok, reason = matches_targets(job, targets)
        if not ok:
            core.log_decision('discover', jid, 'filtered', reason, [job.get('url') or ''])
            continue
        if exclusion := core.salary_exclusion(comp[1], min_pay or 0):
            core.log_decision("discover", jid, "excluded", exclusion,
                              [job.get("url") or ""])
            continue
        conn.execute(
            "INSERT INTO jobs (id, company, title, location, req_id, url, source, posted_at, "
            "deadline, first_seen, last_verified, active, raw_text, raw_html, parsed_json, status, "
            "comp_min, comp_max, comp_currency, comp_text, comp_source) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?,?,NULL,'discovered',?,?,?,?,?)",
            (jid, job["company"], job["title"], job.get("location", ""), job.get("req_id"),
             job.get("url"), job["source"], job.get("posted_at"), job.get("deadline"),
             core.now(), core.now(), job["raw_text"], job.get("raw_html", ""), *comp),
        )
        conn.commit()
        core.log_decision("discover", jid, "new_job",
                          f"{reason}; pay {core.pay_band(comp[1])}",
                          [job.get("url") or ""])
        new_ids.append(jid)
        if parse:
            try:
                apply_parse(conn, jid, job["raw_text"], parse_posting(job),
                            job.get("raw_html", ""), targets)
            except core.ManualTaskPending:
                pass  # answered later; fit.run() re-tries the parse
            except core.JobbotError as e:
                core.log_decision("discover", jid, "parse_failed", str(e), [job.get("url", "")])
    conn.commit()
    return new_ids


RECORDED = ("applied", "responded", "interview", "rejected", "offer", "closed")
PAY_FIELDS = ('comp_min', 'comp_max', 'comp_currency', 'comp_text', 'comp_source')


def pay_fields(row) -> tuple:
    """An atomic range: invalid or non-USD columns cannot drive the USD salary filter."""
    lo, hi, currency, text, source = (row[k] for k in PAY_FIELDS)
    if ((lo is None and hi is None) or currency not in (None, '', 'USD')
            or (lo is not None and lo < 0) or (hi is not None and hi < 0)
            or (lo is not None and hi is not None and lo > hi)):
        return None, None, None, text, None
    return lo, hi, currency, text, source


def close_posting(conn, job_id: str, reason: str) -> None:
    """The posting is gone: inactive, and `closed` unless you already recorded an outcome.
    The closure is automatic, so a posting that comes back reopens (see may_reopen) in the
    stage it had, recorded here as an `auto_closed` action."""
    conn.execute("UPDATE jobs SET active=0 WHERE id=?", (job_id,))
    row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row and row["status"] not in RECORDED:
        conn.execute("UPDATE jobs SET status='closed' WHERE id=?", (job_id,))
        conn.execute("INSERT INTO actions (job_id, actor, action, detail, at) VALUES (?,?,?,?,?)",
                     (job_id, "discover", "auto_closed", row["status"], core.now()))
    conn.commit()
    core.log_decision("discover", job_id, "closed", reason)


def status_before_close(conn, job_id: str) -> str | None:
    row = conn.execute("SELECT detail FROM actions WHERE job_id=? AND action='auto_closed' "
                       "ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
    return row["detail"] if row and row["detail"] in core.STATUSES and row["detail"] not in RECORDED else None


def _on_board(row, company: str, board) -> bool:
    """Does this tracked row belong to the polled board? A public board URL decides,
    whichever source found the row or however it spelled the company. A career-site link
    (?gh_jid=) carries no board slug, so the board's own rows are matched by name."""
    parsed = parse_ats_url(row['url'] or '')
    if board is None:
        return row['company'] == company and row['source'] in ('greenhouse', 'lever', 'ashby')
    if parsed:
        return (parsed[0], parsed[1].lower(), _region(row['url'])) == (board[0], str(board[1]).lower(), board[2])
    return row['company'] == company and row['source'] == board[0]


def mark_missing_inactive(conn, company: str, seen_ids: set[str], board=None) -> int:
    rows = conn.execute("SELECT id, url, company, source FROM jobs WHERE active=1").fetchall()
    gone = [row['id'] for row in rows if _on_board(row, company, board) and row['id'] not in seen_ids]
    for jid in gone:
        conn.execute("UPDATE jobs SET active=0 WHERE id=?", (jid,))
        core.log_decision("discover", jid, "inactive", "no longer on the company board")
    conn.commit()
    return len(gone)


# ------------------------------------------------------------- sources

last_errors: list[str] = []
SOURCE_ERRORS = (httpx.HTTPError, core.JobbotError, ValueError, TypeError, KeyError)


def poll_boards(conn, targets: dict, min_pay: int = 0) -> list[str]:
    new_ids = []
    for c in core.load_companies():
        ats, slug = c.get("ats"), c.get("slug")
        if not ats or not slug:
            last_errors.append("board config")
            core.warn(f"skipping {c.get('name')}: needs ats + slug in companies.yaml")
            continue
        try:
            jobs = (fetch_board(ats, slug, c['region']) if c.get('region') else fetch_board(ats, slug))
        except SOURCE_ERRORS as e:
            core.warn(f"{c.get('name')}: {e}")
            last_errors.append("company board")
            core.log_decision("discover", None, "board_error", f"{c.get('name')}: {e}")
            continue
        name = c.get("name") or slug
        for j in jobs:
            j["company"] = name
        new_ids += upsert_jobs(conn, jobs, targets, min_pay=min_pay)
        seen = {posting_id(conn, j) for j in jobs}
        # A list may be empty or truncated; absence alone is never a closure.
        board = (ats, slug, c.get('region', 'us'))
        if seen:
            recheck(conn, [r for r in active_postings(conn) if r['id'] not in seen and _on_board(r, name, board)],
                    min_pay=min_pay)
    return new_ids



def active_postings(conn):
    return conn.execute("SELECT * FROM jobs WHERE active=1").fetchall()


def refresh_posting(conn, row, fresh: dict, *, min_pay: int) -> None:
    """Refresh a verified row without changing its identity or source."""
    if row['req_id'] and fresh.get('req_id') and row['req_id'] != fresh['req_id']:
        raise core.JobbotError('Live posting ID differs; re-import the correct posting')
    fresh = fresh | {'company': row['company'], 'url': row['url'], 'req_id': row['req_id'] or fresh.get('req_id')}
    upsert_jobs(conn, [fresh], {}, parse=False, min_pay=min_pay, verified_id=row['id'])


def recheck(conn, rows, *, min_pay: int = 0) -> None:
    for row in rows:
        url = row['url'] or ''
        parsed = parse_ats_url(url)
        if not parsed:
            continue
        try:
            fresh = None
            if parsed[0] == 'ashby' and row['source'] == 'ashby':
                live = not ashby_posting_gone(parsed[1], parsed[2])
            else:
                fresh = fetch_by_url(url)
                live = fresh is not None
            if fresh:
                refresh_posting(conn, row, fresh, min_pay=min_pay)
        except SOURCE_ERRORS as exc:
            last_errors.append('posting recheck')
            core.warn(f"posting recheck failed ({type(exc).__name__}) for {row['id']}")
            continue
        if not live:
            close_posting(conn, row['id'], 'posting confirmed missing by its ATS endpoint')
        elif not fresh:
            conn.execute('UPDATE jobs SET last_verified=? WHERE id=? AND active=1', (core.now(), row['id']))
            conn.commit()


def _company_name_for(slug: str, ats: str | None = None) -> str:
    for c in core.load_companies():
        if c.get("slug") == slug and (ats is None or c.get("ats") == ats):
            return c.get("name") or slug
    return slug


def ingest_urls(conn, urls: Iterable[str], targets: dict, source: str,
                min_pay: int = 0) -> list[str]:
    new_ids = []
    for url in dict.fromkeys(urls):
        parsed = parse_ats_url(url)
        if not parsed:
            continue
        try:
            job = fetch_by_url(url)
            if job is None:
                continue
            job["company"] = _company_name_for(parsed[1], parsed[0])
            job["source"] = source
            new_ids += upsert_jobs(conn, [job], targets, min_pay=min_pay)
        except (httpx.HTTPError, core.JobbotError, ValueError, TypeError, KeyError) as e:
            last_errors.append("posting ingestion")
            core.warn(f"posting ingestion skipped ({type(e).__name__}): {url}")
            continue
    return new_ids


def _authorize_gmail(creds_path, scopes, interactive):
    if not interactive:
        raise core.JobbotError('Gmail authorization required; run `python jobbot.py gmail-auth` interactively')
    from google_auth_oauthlib.flow import InstalledAppFlow
    return InstalledAppFlow.from_client_secrets_file(str(creds_path), scopes).run_local_server(
        port=0, timeout_seconds=120)


def gmail_credentials(interactive: bool = False):
    creds_path = core.DATA / "credentials.json"
    if not creds_path.exists():
        return None
    scopes = ["https://www.googleapis.com/auth/gmail.readonly"]
    token_path = core.DATA / "token.json"
    creds = None
    if token_path.exists():
        from google.oauth2.credentials import Credentials
        creds = Credentials.from_authorized_user_file(str(token_path), scopes)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            from google.auth.transport.requests import Request
            from google.auth.exceptions import RefreshError
            try:
                creds.refresh(Request())
            except RefreshError:
                creds = _authorize_gmail(creds_path, scopes, interactive)
        else:
            creds = _authorize_gmail(creds_path, scopes, interactive)
        core.write_private(token_path, creds.to_json())
    return creds


def gmail_alert_bodies(label: str = "jobbot/alerts", days: int = 3, *, after: int | None = None) -> list[str]:
    """Read all pages of alerts using existing credentials; never open an interactive login."""
    creds = gmail_credentials()
    if creds is None:
        return []
    from googleapiclient.discovery import build
    messages = build("gmail", "v1", credentials=creds, cache_discovery=False).users().messages()
    q = f'label:"{label}" ' + (f'after:{after}' if after is not None else f'newer_than:{days}d')
    bodies: list[str] = []
    page: dict = {}
    while True:
        batch = messages.list(userId="me", q=q, maxResults=100, **page).execute()
        for m in batch.get("messages", []):
            full = messages.get(userId="me", id=m["id"], format="full").execute()
            bodies += _walk_parts(full.get("payload", {}))
        if not batch.get('nextPageToken'):
            break
        page = {'pageToken': batch['nextPageToken']}
    return bodies


def alert_urls(bodies: Iterable[str]) -> list[str]:
    """Public ATS posting links in alert email bodies."""
    urls = [u for body in bodies for u in re.findall(r"https?://[^\s\"'<>]+", body)]
    return [u for u in dict.fromkeys(urls) if parse_ats_url(u)]


def gmail_alert_urls(label: str = "jobbot/alerts", days: int = 3, *, after: int | None = None) -> list[str]:
    return alert_urls(gmail_alert_bodies(label, days, after=after))


def _walk_parts(part: dict) -> Iterable[str]:
    data = part.get("body", {}).get("data")
    if data:
        yield base64.urlsafe_b64decode(data + "==").decode("utf-8", "ignore")
    for p in part.get("parts", []) or []:
        yield from _walk_parts(p)


def web_search_urls(targets: dict, max_queries: int = 4) -> list[str]:
    """Ask Claude's web search for postings, restricted to public ATS domains."""
    titles = targets.get("titles", [])[:max_queries]
    if not titles or core.is_manual():
        return []  # manual mode: Claude searches in chat and runs `jobbot.py ingest URL...`
    cfg = core.model_for("fit")
    locations = ", ".join(targets.get("locations", [])) or "United States"
    prompt = (
        "Find currently open job postings for these roles: "
        + "; ".join(titles) + f". Locations: {locations}. Seniority: "
        + ", ".join(targets.get("seniority", [])) + ". Return the posting URLs."
    )
    messages = [{"role": "user", "content": prompt}]
    urls: list[str] = []
    for _ in range(3):  # resume pause_turn at most twice
        import anthropic
        try:
            resp = core.client().messages.create(
                model=cfg["model"], max_tokens=8000, messages=messages,
                tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 8,
                        "allowed_domains": ATS_DOMAINS}],
            )
        except (anthropic.AnthropicError, httpx.HTTPError) as e:
            raise core.JobbotError(f'Web search request failed ({type(e).__name__})') from e
        core.record_usage('web_search', cfg['model'], resp)
        for block in resp.content:
            if block.type == "web_search_tool_result" and isinstance(block.content, list):
                urls += [r.url for r in block.content if getattr(r, "url", None)]
            elif block.type == "text":
                urls += re.findall(r"https?://[^\s)\]]+", block.text)
        if resp.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": resp.content})
    return [u for u in dict.fromkeys(urls) if parse_ats_url(u)]


def run(web: bool = True, alerts: bool = True, simplify: bool = True) -> list[str]:
    last_errors.clear()
    profile = core.load_profile()
    targets = profile.get("targets", {})
    min_pay = core.min_salary(profile)
    conn = core.connect()
    new_ids = poll_boards(conn, targets, min_pay)
    if simplify:
        from . import simplify as simplify_lists
        try:
            result = simplify_lists.run(conn, targets, min_pay)
            new_ids += result["new_ids"]
            last_errors.extend(result.get("errors", []))
            if result["manual"]:
                core.warn(f"{result['manual']} Simplify listing(s) need a pasted description: "
                          f"{result['manual_path']}")
            if result.get("closed"):
                core.warn(f"{len(result['closed'])} tracked job(s) closed: Simplify listing closed or posting gone")
        except Exception as e:
            last_errors.append("Simplify")
            core.warn(f"Simplify lists skipped: {e}")
    if alerts:
        try:
            cursor = core.DATA / '.gmail-alert-cursor'
            now = int(datetime.now(timezone.utc).timestamp())
            after = int(cursor.read_text()) if cursor.exists() else now - 30 * 86400
            before_errors = len(last_errors)
            bodies = gmail_alert_bodies(after=max(0, after - 3600))
            new_ids += ingest_urls(conn, alert_urls(bodies), targets, "alert_email", min_pay)
            from . import browse
            queued = browse.queue_alert_links(conn, bodies)
            if queued:
                core.warn(f"{queued} alert link(s) on sites jobbot does not fetch need a pasted description: "
                          f"{browse.alert_queue_paths()[0]}")
            if (core.DATA / 'credentials.json').exists() and len(last_errors) == before_errors:
                core.write_private(cursor, str(now))
        except Exception as e:
            last_errors.append('Gmail alerts')
            core.warn(f"gmail alerts skipped: {e}")
    if web:
        try:
            new_ids += ingest_urls(conn, web_search_urls(targets), targets, "web", min_pay)
        except Exception as e:
            last_errors.append("web search")
            core.warn(f"web search skipped: {e}")
    recheck(conn, [r for r in active_postings(conn) if r['source'] in ('web', 'alert_email') and
                   r['id'] not in new_ids and (r['last_verified'] or '')[:10] != core.now()[:10]], min_pay=min_pay)
    from . import dedupe
    try:   # the same posting from two sources becomes one job
        merged = dedupe.run(conn, strong_only=True)["merged"]
    except Exception as e:  # never lose a discovery run to a merge problem
        core.warn(f"duplicate merge skipped: {e}")
        merged = []
    gone = {i for m in merged for i in m["ids"] if i != m.get("kept")}
    # A new row merged into a job you already had is not new.
    gone |= {m["kept"] for m in merged if not set(m["ids"]) <= set(new_ids)}
    if merged:
        core.warn(f"merged {len(gone)} duplicate job(s) found by more than one source")
    return sort_by_pay(conn, [i for i in dict.fromkeys(new_ids) if i not in gone])


def sort_by_pay(conn, job_ids: list[str]) -> list[str]:
    """Highest pay first; unlisted pay last."""
    if not job_ids:
        return []
    rows = conn.execute(
        f"SELECT j.id FROM jobs j WHERE j.id IN ({','.join('?' * len(job_ids))}) "
        f"ORDER BY {core.PAY_ORDER_SQL}", job_ids).fetchall()
    return [r["id"] for r in rows]


def add_manual(company: str, title: str, text: str, location: str = "", url: str = "",
               req_id: str = "", source: str = "manual") -> str:
    """Phase 1 entry point: paste any JD. Skips target filtering."""
    conn = core.connect()
    job = {"company": company, "title": title, "location": location, "url": url or None,
           "req_id": req_id or None, "source": source, "raw_text": text, "raw_html": ""}
    job |= _pay_from_text(text)
    jid = posting_id(conn, job)
    if conn.execute("SELECT 1 FROM jobs WHERE id=?", (jid,)).fetchone():
        upsert_jobs(conn, [job], targets={}, parse=False)
        return jid
    ids = upsert_jobs(conn, [job], targets={}, parse=True)
    return ids[0] if ids else jid
