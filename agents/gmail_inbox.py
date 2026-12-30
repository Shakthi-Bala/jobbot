"""Read-only Gmail scan for job updates forwarded by one configured sender."""
from __future__ import annotations

import base64
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses, parsedate_to_datetime
from html import escape

from . import core, discover, outlook, tracker

ADDRESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+%-]*@[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}")
HEADER = re.compile(r"^\s*(From|Sent|Date|To|Cc|Subject):[ \t]*(.*)$", re.I)
FORWARD = re.compile(r"^\s*(?:[-_]{2,}\s*(?:forwarded message|original message)?\s*[-_]*|begin forwarded message:)\s*$", re.I)
QUOTED = re.compile(r"^\s*(?:>|On\b.{0,500}\bwrote:\s*$)", re.I)
OUTCOME_PATTERNS = {outcome: re.compile(pattern, re.I) for outcome, pattern in {
    "rejected": (r"\b(?:we (?:will not|won['’]t|are unable to|have decided not to) (?:be )?(?:move|moving|proceed|proceeding) "
                 r"(?:forward |ahead )?with (?:you|your (?:application|candidacy))|"
                 r"we (?:have )?(?:decided|chosen) to (?:move forward with|pursue) other candidates|"
                 r"your application (?:was|has) not been selected|you (?:were|have) not been selected)\b"),
    "offer": (r"\b(?:(?:pleased|delighted|excited|happy) to offer you|we would like to offer you) "
              r"(?:the (?:[\w/-]+ ){0,6}(?:role|position|job|internship)|(?:a |an )(?:full-time |part-time )?(?:job|internship))\b|"
              r"\b(?:pleased|delighted|excited) to extend (?:you )?(?:a |an )?(?:formal |conditional )?"
              r"(?:job offer|employment offer|offer of employment)\b"),
    "interview": (r"\b(?:(?:we would|we['’]d) (?:like|love) to invite you (?:to|for) (?:an? |the |your )?(?:[^.!?]{0,35} )?interview|"
                  r"(?:please )?(?:schedule|book|confirm) your (?:[^.!?]{0,30} )?interview|"
                  r"your (?:[^.!?]{0,30} )?interview (?:has been|is) (?:scheduled|confirmed))\b"),
    "responded": (r"\b(?:(?:we would|we['’]d) (?:like|love) to (?:discuss your application|learn more about your (?:experience|background))|"
                  r"(?:we are|we['’]re) (?:moving|proceeding) (?:forward|ahead) with your (?:application|candidacy))\b"),
}.items()}
REVIEW_TERMS = re.compile(
    r"\b(?:job offer|offer letter|offer of employment|accepted (?:our|the|this) offer|"
    r"(?:you|your application) (?:have|has) been accepted|"
    r"interview (?:invitation|request|cancellation|cancelled|canceled|reschedule)|"
    r"(?:invite|reschedule|cancel)\b[^.!?]{0,65}\binterview|"
    r"not selected for|other candidates|position has been filled|"
    r"(?:unfortunately|regret to inform you)\b[^.!?]{0,100}\b(?:application|candidacy|position|role))\b", re.I)
NEGATED = re.compile(r"\b(?:no longer|not (?:able|planning|going|ready) to|unable to|"
                     r"if we|may (?:invite|offer|schedule)|not (?:a|an) (?:job |employment )?offer)\b", re.I)
ADVANCES = {
    "applied": {"responded", "interview", "offer", "rejected"},
    "responded": {"interview", "offer", "rejected"},
    "interview": {"offer", "rejected"},
}


def config_path():
    return core.DATA / "gmail_inbox.yaml"


def _settings():
    cfg = core.load_yaml(config_path(), {})
    keys = ("account", "forwarder")
    if not isinstance(cfg, dict) or any(not ADDRESS.fullmatch(str(cfg.get(key, ""))) for key in keys):
        raise core.JobbotError(f"Set account and forwarder email addresses in {config_path()} (see docs/configuration.md)")
    return tuple(cfg[key].lower() for key in keys)


def _address(value: str) -> str:
    addresses = getaddresses([value])
    return addresses[0][1].lower() if len(addresses) == 1 else ""


def _header(message: dict, name: str) -> str:
    return next((h["value"] for h in message.get("payload", {}).get("headers", [])
                 if h["name"].lower() == name.lower()), "")


def _html_text(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select("script, style, head, [hidden], [aria-hidden=true], [style]"):
        if tag.name not in {"script", "style", "head"} and not (tag.has_attr("hidden")
                or tag.get("aria-hidden") == "true"
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", str(tag.get("style", "")), re.I)):
            continue
        if tag.parent is not None:
            tag.decompose()
    # Preserve line breaks without splitting <b>From:</b> from the address on the same line.
    for tag in soup.find_all(["br", "hr", "div", "p", "tr", "li"]):
        tag.insert_after("\n")
    return soup.get_text()


def _body(part: dict) -> str:
    mime = part.get("mimeType")
    if part.get("filename") or mime == "message/rfc822":
        return ""
    data = part.get("body", {}).get("data")
    if data and mime in {"text/plain", "text/html"}:
        text = base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace")
        return _html_text(text) if mime == "text/html" else text
    parts = part.get("parts", [])
    if mime == "multipart/alternative":
        parts = sorted(parts, key=lambda p: p.get("mimeType") != "text/plain")
        return next((text for p in parts if (text := _body(p)).strip()), "")
    return "\n".join(filter(None, map(_body, parts)))


def _forward(lines: list[str], start: int):
    """Recognize an inline Outlook/Gmail header block, not an arbitrary From: line."""
    fields: dict[str, str] = {}
    for i in range(start, min(start + 18, len(lines))):
        line = lines[i]
        if not line.strip():
            continue
        match = HEADER.match(line.lstrip("\ufeff"))
        if not match or (not fields and match[1].lower() != "from"):
            break
        fields[match[1].lower()] = match[2]
        if "subject" in fields and ("date" in fields or "sent" in fields) and _address(fields.get("from", "")):
            return i + 1, fields
    return None


def _original(message: dict) -> tuple[str, str, str, str]:
    subject = re.sub(r"^(?:(?:fw|fwd):\s*)+", "", _header(message, "subject"), flags=re.I)
    lines = _body(message.get("payload", {})).splitlines()
    sender, sent = "", ""
    for i, line in enumerate(lines):
        if QUOTED.match(line):
            break
        if _forward(lines, i) or FORWARD.match(line):
            start = i + 1 if FORWARD.match(line) else i
            if (found := _forward(lines, start)) is not None:
                start, fields = found
                sender = _address(fields["from"])
                subject = fields["subject"] or subject
                sent = fields.get("date", fields.get("sent", ""))
            lines = lines[start:]
            break
    # Do not classify the forwarded recruiter's quoted history.
    for i, line in enumerate(lines):
        if FORWARD.match(line) or QUOTED.match(line) or _forward(lines, i):
            lines = lines[:i]
            break
    return sender, subject, "\n".join(lines), sent


def _classify(subject: str, body: str) -> tuple[str, str]:
    text = re.sub(r"\s+", " ", body)
    hits = {outcome for outcome, pattern in OUTCOME_PATTERNS.items() if pattern.search(text)}
    if len(hits) > 1 or (hits and NEGATED.search(text)):
        return "", "mixed or conditional wording"
    if hits:
        return hits.pop(), ""
    if REVIEW_TERMS.search(f"{subject} {text}"):
        return "", "no clear application outcome"
    return "", ""


def _mentions(value: str, text: str) -> bool:
    tokens = re.findall(r"[\w]+", value.lower())
    return bool(tokens and re.search(r"(?<!\w)" + r"[^\w]+".join(map(re.escape, tokens)) + r"(?!\w)", text))


def _match(jobs: list[dict], sender: str, subject: str, body: str) -> tuple[list[dict], bool]:
    text = f"{subject}\n{body}".lower()
    labels = set(outlook._domain_labels(sender))
    named, exact, by_req = [], [], []
    for job in jobs:
        company = job["company"] or ""
        short = re.sub(outlook.SUFFIXES, "", company.lower()).strip(" .,\t")
        req = (job["req_id"] or "").strip()
        company_named = (_mentions(company, text) or (len(short) >= 4 and _mentions(short, text))
                         or bool(outlook._company_keys(company) & labels))
        title_named = len(outlook._compact(job["title"])) >= 6 and _mentions(job["title"], text)
        if company_named or title_named:
            named.append(job)
        if company_named and title_named:
            exact.append(job)
        if company_named and len(outlook._compact(req)) >= 3 and _mentions(req, text):
            by_req.append(job)
    return (by_req or exact or named), bool(by_req or exact)


def _messages(users, forwarder: str, since: datetime):
    mailbox = users.messages()
    page = None
    while True:
        result = mailbox.list(userId="me", q=f"from:{forwarder} after:{int(since.timestamp())}",
                              maxResults=100, pageToken=page).execute()
        for item in result.get("messages", []):
            args = {"userId": "me", "id": item["id"]}
            meta = mailbox.get(**args, format="metadata", metadataHeaders=["From"]).execute()
            if _address(_header(meta, "from")) == forwarder:
                full = mailbox.get(**args, format="full").execute()
                if _address(_header(full, "from")) == forwarder:
                    yield full
        page = result.get("nextPageToken")
        if not page:
            break


def _review(entries: list[dict]) -> None:
    path = core.OUT / "gmail_inbox_review.md"
    seen = path.read_text() if path.exists() else "# Forwarded Gmail updates to review\n"
    lines = [seen.rstrip()]
    for entry in entries:
        marker = f"<!-- gmail:{entry['id']} -->"
        if marker in seen:
            continue
        candidates = ", ".join(f"`{j['id']}`" for j in entry["jobs"]) or "none"
        lines += ["", f"## {entry['date']}: {escape(entry['subject'])} {marker}",
                  f"- {entry['reason']}. Candidate jobs: {candidates}."]
    if len(lines) > 1:
        core.write_private(path, "\n".join(lines) + "\n")


def _sent_at(value: str, received: datetime) -> datetime | None:
    try:
        sent = parsedate_to_datetime(value)
    except (ValueError, TypeError, OverflowError):
        value = ' '.join(value.replace(' at ', ' ').split())
        for fmt in ('%A, %B %d, %Y %I:%M %p', '%a, %b %d, %Y %I:%M %p'):
            try:
                sent = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if sent.tzinfo is None:
        # No timezone in the forward: use the earliest plausible UTC date.
        sent = sent.replace(tzinfo=timezone.utc) - timedelta(hours=14)
    return min(received, sent).astimezone(timezone.utc)


def scan(*, days: int = 60, dry_run: bool = False) -> dict:
    from google.auth.exceptions import GoogleAuthError
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    if days < 1:
        raise core.JobbotError("--days must be positive")
    account, forwarder = _settings()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        creds = discover.gmail_credentials()
        if creds is None:
            raise core.JobbotError(f"Add a Google Desktop OAuth client at {core.DATA / 'credentials.json'}, "
                                   "then run `python jobbot.py gmail-auth`")
        users = build("gmail", "v1", credentials=creds, cache_discovery=False).users()
        profile = users.getProfile(userId="me").execute()
        if profile.get("emailAddress", "").lower() != account:
            raise core.JobbotError("Gmail token is for the wrong account; move data/token.json aside and run gmail-auth")
        messages = sorted(_messages(users, forwarder, since), key=lambda msg: int(msg["internalDate"]))
    except HttpError as e:
        raise core.JobbotError(f"Gmail request failed (HTTP {e.resp.status}); check Gmail API setup and authorization") from e
    except (GoogleAuthError, OSError) as e:
        raise core.JobbotError(f"Gmail connection or authorization failed ({type(e).__name__})") from e

    with closing(core.connect()) as conn:
        jobs = [dict(row) for row in conn.execute(
            "SELECT id, company, title, req_id, status, (SELECT MAX(at) FROM actions WHERE job_id=jobs.id "
            "AND (action='applied' OR (actor='me' AND action IN ('responded','interview','offer','rejected','closed')))) "
            "AS last_manual FROM jobs WHERE status IN ('applied','responded','interview','offer','rejected','closed')")]
        processed = {row['detail'].split(' ', 2)[1] for row in conn.execute(
            "SELECT detail FROM actions WHERE actor='gmail' AND detail LIKE 'Gmail % %'")}
    recorded: list[dict] = []
    review: list[dict] = []
    seen: set[str] = set()
    for message in messages:
        message_id = message["id"]
        if message_id in seen:
            continue
        seen.add(message_id)
        if message_id in processed:
            continue
        sender, subject, body, sent = _original(message)
        outcome, reason = _classify(subject, body)
        if not (outcome or reason):
            continue
        candidates, exact = _match(jobs, sender, subject, body)
        subject = ' '.join(re.sub(r'[\x00-\x1f\x7f-\x9f]', ' ', subject).split())[:200]
        received = datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc)
        date = received.date().isoformat()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", message_id):
            raise core.JobbotError("Gmail returned an unexpected message ID")
        entry = {"id": message_id, "subject": subject, "date": date, "jobs": candidates, "outcome": outcome}
        if outcome and exact and len(candidates) == 1 and sender:
            job = candidates[0]
            status = job["status"]
            if outcome == status or (outcome == "responded" and status == "interview"):
                continue
            sent_at = _sent_at(sent, received)
            if outcome not in ADVANCES.get(status, set()):
                reason = f"would overwrite a job already marked {status}"
            elif job['last_manual'] and (sent_at is None or sent_at.isoformat() < job['last_manual']):
                reason = 'cannot verify that the message postdates the latest manual status or application date'
            else:
                note = f"Gmail {message_id} {date}: {subject}"
                if dry_run or tracker.record_outcome(job["id"], outcome, note, actor="gmail", expected_status=status):
                    job["status"] = outcome
                    recorded.append({**entry, "job": job})
                    continue
                reason = "tracker status changed during the scan"
        else:
            reason = reason or ("could not verify an inline forward" if not sender else
                                "no unique match by company and role or requisition ID")
        review.append({**entry, "reason": reason})
    if not dry_run:
        _review(review)
    return {"screened": len(seen), "recorded": recorded, "review": review}
