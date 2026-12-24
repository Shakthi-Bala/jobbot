"""Read-only Outlook (Microsoft 365) scan that records rejection emails as outcomes.

Limits, enforced in code:
- Requests only the delegated `Mail.Read` scope (plus `offline_access` for refresh) and refuses
  a token that carries any send or write permission. No request to Graph is anything but GET.
- Screens new messages in the configured folders by sender and subject only. A body is
  downloaded only when the sender or subject names a company you applied to.
- Stores nothing from an email except the subject and date in the outcome note.
- Records `rejected` only for a clear rejection that matches exactly one applied job;
  anything less certain goes to `out/inbox_review.md` for you to decide.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import yaml

from . import core

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = "https://graph.microsoft.com/Mail.Read offline_access"
# Granted scopes containing these are refused: jobbot must never be able to send or change mail.
FORBIDDEN_SCOPE = re.compile(r"send|readwrite|\.write|full_access", re.I)
OPEN_STATUSES = ("applied", "responded", "interview")
# Shared senders whose domain says nothing about the employer.
GENERIC_DOMAINS = {
    "greenhouse", "greenhouse-mail", "lever", "ashbyhq", "ashby", "myworkday", "myworkdayjobs", "workday",
    "smartrecruiters", "icims", "jobvite", "rippling", "bamboohr", "workable", "gmail", "outlook",
    "hotmail", "yahoo", "linkedin", "indeed", "successfactors", "taleo", "oraclecloud", "breezy",
    "recruitee", "teamtailor", "dover", "gem", "wellfound", "ycombinator", "notifications", "mail",
}
STRONG = [re.compile(p, re.I) for p in (
    r"(decided|chosen|elected|opted) (not )?to (move|proceed|go) (forward|ahead) with (other|another|a different) candidate",
    r"(move|moving|proceed|proceeding|go|going) (forward|ahead) with (other|another|a different) (candidate|applicant)",
    r"(not|won't|will not|unable to) (be )?(moving|move|proceeding|proceed|going|go) (forward|ahead) with your (application|candidacy)",
    r"decided not to (move|proceed|go) (forward|ahead)",
    r"(decided|chosen) to pursue other candidates",
    r"regret to inform you",
    r"your application (was|has) not been selected|not (been )?selected (you )?for (this|the) (role|position)",
    r"(position|role) has (now )?been filled",
    r"(other|another) candidates? whose (qualifications|experience|background|skills)",
    r"not (to )?(be )?(moving|move) forward (with you|at this time)",
)]
WEAK = re.compile(r"\bunfortunately\b|\bnot a (fit|match)\b|\bwill not be (moving|proceeding)\b", re.I)
WEAK_CONTEXT = re.compile(r"\b(application|candidacy|candidates?|position|role)\b", re.I)


class AuthRequired(core.JobbotError):
    pass


# --------------------------------------------------------------------- config and auth

def config_path():
    return core.DATA / "outlook.yaml"


def token_path():
    return core.DATA / "outlook_token.json"


def cursor_path():
    return core.DATA / ".outlook-cursor"


def load_config() -> dict | None:
    path = config_path()
    if not path.exists():
        return None
    cfg = yaml.safe_load(path.read_text()) or {}
    if not cfg.get("client_id"):
        raise core.JobbotError(f"{path} needs client_id (your Azure app registration's Application ID)")
    cfg.setdefault("tenant", "organizations")
    cfg.setdefault("folders", ["inbox"])
    return cfg


def _authority(cfg: dict) -> str:
    return f"https://login.microsoftonline.com/{cfg['tenant']}/oauth2/v2.0"


def _check_scopes(granted: str) -> None:
    bad = [s for s in granted.split() if FORBIDDEN_SCOPE.search(s)]
    if bad:
        raise core.JobbotError(
            f"Token carries {', '.join(bad)}; jobbot accepts read-only mail access only. Remove those "
            "API permissions from the Azure app registration, then run `python jobbot.py outlook-auth`.")


def _save(token: dict) -> dict:
    _check_scopes(token.get("scope", ""))
    saved = {"access_token": token["access_token"], "refresh_token": token.get("refresh_token"),
             "expires_at": int(time.time()) + int(token.get("expires_in", 3600)) - 120,
             "scope": token.get("scope", "")}
    core.write_private(token_path(), json.dumps(saved))
    return saved


def authorize(cfg: dict, *, client: httpx.Client | None = None, sleep=time.sleep) -> dict:
    """Interactive device-code sign-in: you enter a code at microsoft.com/devicelogin."""
    client = client or httpx.Client(timeout=30)
    r = client.post(f"{_authority(cfg)}/devicecode", data={"client_id": cfg["client_id"], "scope": SCOPES})
    flow = r.json()
    if "device_code" not in flow:
        raise core.JobbotError(f"Microsoft sign-in failed: {flow.get('error_description') or flow}")
    print(flow.get("message") or f"Open {flow['verification_uri']} and enter {flow['user_code']}")
    interval, deadline = int(flow.get("interval", 5)), time.time() + int(flow.get("expires_in", 900))
    while time.time() < deadline:
        sleep(interval)
        token = client.post(f"{_authority(cfg)}/token", data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": cfg["client_id"], "device_code": flow["device_code"]}).json()
        if "access_token" in token:
            return _save(token)
        if token.get("error") == "slow_down":
            interval += 5
        elif token.get("error") != "authorization_pending":
            raise core.JobbotError(f"Microsoft sign-in failed: {token.get('error_description') or token}")
    raise core.JobbotError("Microsoft sign-in timed out; run `python jobbot.py outlook-auth` again")


def access_token(cfg: dict, *, client: httpx.Client | None = None) -> str:
    """A valid token from the saved one; never opens an interactive sign-in."""
    if not token_path().exists():
        raise AuthRequired("Outlook authorization required; run `python jobbot.py outlook-auth` interactively")
    saved = json.loads(token_path().read_text())
    _check_scopes(saved.get("scope", ""))
    if saved.get("expires_at", 0) > time.time():
        return saved["access_token"]
    if not saved.get("refresh_token"):
        raise AuthRequired("Outlook authorization expired; run `python jobbot.py outlook-auth`")
    client = client or httpx.Client(timeout=30)
    token = client.post(f"{_authority(cfg)}/token", data={
        "grant_type": "refresh_token", "client_id": cfg["client_id"],
        "refresh_token": saved["refresh_token"], "scope": SCOPES}).json()
    if "access_token" not in token:
        raise AuthRequired("Outlook authorization expired; run `python jobbot.py outlook-auth`")
    token.setdefault("refresh_token", saved["refresh_token"])
    return _save(token)["access_token"]


# --------------------------------------------------------------------- Graph (GET only)

def _get(client: httpx.Client, token: str, url: str, params: dict | None = None, *, text_body=False) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    if text_body:
        headers["Prefer"] = 'outlook.body-content-type="text"'
    r = client.get(url, params=params, headers=headers)
    if r.status_code >= 400:
        raise core.JobbotError(f"Outlook request failed ({r.status_code}): {r.text[:200]}")
    return r.json()


def message_headers(client, token, folder: str, since: str):
    """Sender, subject and date of messages received since `since`; no bodies."""
    url = f"{GRAPH}/me/mailFolders/{quote(folder)}/messages"
    params = {"$select": "id,subject,from,receivedDateTime", "$top": "50",
              "$filter": f"receivedDateTime ge {since}", "$orderby": "receivedDateTime asc"}
    while url:
        page = _get(client, token, url, params)
        yield from page.get("value", [])
        url, params = page.get("@odata.nextLink"), None


def message_body(client, token, message_id: str) -> str:
    msg = _get(client, token, f"{GRAPH}/me/messages/{quote(message_id)}", {"$select": "body"}, text_body=True)
    return (msg.get("body") or {}).get("content", "")


# --------------------------------------------------------------------- matching and classification

def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


SUFFIXES = r"\b(inc|llc|ltd|corp|corporation|co|company|technologies|technology|labs?|ai|robotics|systems)\b\.?"


def _company_keys(company: str) -> set[str]:
    """Compact forms of a company name: full, and without suffixes such as 'AI' or 'Inc'."""
    full = _compact(company)
    short = _compact(re.sub(SUFFIXES, "", (company or "").lower()))
    return {k for k in (full, short) if len(k) >= 4} or ({full} if full else set())


def _domain_labels(address: str) -> list[str]:
    domain = (address or "").rsplit("@", 1)[-1].lower()
    return [label for label in domain.split(".")[:-1] if label not in GENERIC_DOMAINS
            and not any(g in label for g in ("greenhouse", "workday", "lever", "ashby"))
            and label not in {"com", "org", "net", "edu", "io", "co", "ai", "us", "www", "jobs", "careers",
                              "email", "apply", "hire", "talent", "recruiting", "noreply", "no-reply"}]


def companies_named(meta: dict, jobs: list) -> set[str]:
    """Applied companies named by the sender or subject of a message."""
    sender = (meta.get("from") or {}).get("emailAddress") or {}
    words = f"{sender.get('name', '')} {meta.get('subject', '')}".lower()
    haystack = _compact(words)
    labels = [_compact(label) for label in _domain_labels(sender.get("address", ""))]
    named = set()
    for job in jobs:
        for key in _company_keys(job["company"]):
            if len(key) < 4:   # short names such as "1X": whole word or exact domain only
                hit = re.search(rf"(?<![a-z0-9]){re.escape(job['company'].lower())}(?![a-z0-9])", words) \
                    or key in labels
            else:
                hit = key in haystack or any(label == key or (len(label) >= 4 and key.startswith(label))
                                             for label in labels)
            if hit:
                named.add(job["company"])
                break
    return named


def classify(subject: str, body: str) -> str:
    """'strong', 'weak' or '' for how clearly the email is a rejection."""
    text = re.sub(r"\s+", " ", f"{subject} {body}")
    if any(p.search(text) for p in STRONG):
        return "strong"
    if WEAK.search(text) and WEAK_CONTEXT.search(text):
        return "weak"
    return ""


def pick_job(candidates: list, subject: str, body: str):
    """The single applied job an email refers to, or None if it is ambiguous."""
    if len(candidates) == 1:
        return candidates[0]
    text = _compact(f"{subject} {body}")
    titled = [j for j in candidates if len(_compact(j["title"])) >= 6 and _compact(j["title"]) in text]
    return titled[0] if len(titled) == 1 else None


# --------------------------------------------------------------------- scan

def _review(entries: list[dict]) -> None:
    path = core.OUT / "inbox_review.md"
    seen = path.read_text() if path.exists() else "# Outlook emails to review\n\nRecord with `python jobbot.py outcome JOB_ID rejected`.\n"
    new = [e for e in entries if f"<!-- {e['id']} -->" not in seen]
    if not new:
        return
    lines = [seen.rstrip("\n"), ""]
    for e in new:
        options = ", ".join(f"`{j['id']}` {j['company']} - {j['title']}" for j in e["jobs"]) or "none"
        lines += [f"## {e['date']}: {e['subject']} <!-- {e['id']} -->",
                  f"- From: {e['sender']}", f"- Why review: {e['reason']}", f"- Applied jobs: {options}", ""]
    core.OUT.mkdir(parents=True, exist_ok=True)
    core.write_private(path, "\n".join(lines))


def scan(*, days: int = 60, dry_run: bool = False, client: httpx.Client | None = None) -> dict:
    """Find rejection emails for applied jobs; record clear ones, queue the rest for review."""
    try:
        return _scan(days, dry_run, client)
    except httpx.HTTPError as e:
        raise core.JobbotError(f"Outlook unreachable ({type(e).__name__})") from e


def _scan(days: int, dry_run: bool, client: httpx.Client | None) -> dict:
    cfg = load_config()
    if cfg is None:
        return {"configured": False}
    from . import tracker
    client = client or httpx.Client(timeout=30)
    token = access_token(cfg, client=client)
    started = datetime.now(timezone.utc)
    if cursor_path().exists():
        since = datetime.fromisoformat(cursor_path().read_text().strip()) - timedelta(hours=1)
    else:
        since = started - timedelta(days=days)
    since_s = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = core.connect()
    try:
        jobs = conn.execute("SELECT id, company, title, status FROM jobs WHERE status IN (?,?,?)",
                            OPEN_STATUSES).fetchall()
    finally:
        conn.close()
    result = {"configured": True, "screened": 0, "opened": 0, "recorded": [], "review": [], "since": since_s}
    if not jobs:
        return result
    done: set[str] = set()
    for folder in cfg["folders"]:
        for meta in message_headers(client, token, folder, since_s):
            result["screened"] += 1
            named = companies_named(meta, jobs)
            if not named:
                continue
            body = message_body(client, token, meta["id"])
            result["opened"] += 1
            subject = meta.get("subject") or ""
            strength = classify(subject, body)
            if not strength:
                continue
            candidates = [j for j in jobs if j["company"] in named and j["id"] not in done]
            if not candidates:
                continue
            sender = ((meta.get("from") or {}).get("emailAddress") or {})
            date = (meta.get("receivedDateTime") or "")[:10]
            job = pick_job(candidates, subject, body)
            if strength == "strong" and job is not None:
                note = f"Outlook rejection email {date}: {subject}"[:300]
                if not dry_run:
                    tracker.record_outcome(job["id"], "rejected", note, actor="outlook")
                done.add(job["id"])
                result["recorded"].append({"job_id": job["id"], "company": job["company"],
                                           "title": job["title"], "subject": subject, "date": date})
            else:
                reason = "wording is not a clear rejection" if strength == "weak" else \
                    "more than one applied job at this company"
                result["review"].append({"id": meta["id"], "subject": subject, "date": date, "reason": reason,
                                         "sender": f"{sender.get('name', '')} <{sender.get('address', '')}>",
                                         "jobs": [dict(j) for j in candidates]})
    if not dry_run:
        _review(result["review"])
        core.write_private(cursor_path(), started.isoformat(timespec="seconds"))
    return result
