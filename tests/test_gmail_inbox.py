import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from agents import core, discover, gmail_inbox, tracker
from jobbot import main

ACCOUNT = "candidate@gmail.com"
FORWARDER = "candidate@university.example"
NOW = datetime.now(timezone.utc)
REJECT = "We have decided to move forward with other candidates."
INVITE = "We'd like to invite you to an interview."
OFFER = "We are pleased to offer you the Robotics Engineer position."
REPLY = "We would love to learn more about your experience."


def _jobs(*rows):
    with closing(core.connect()) as conn, conn:
        conn.executemany("INSERT INTO jobs(id, company, title, req_id, status) VALUES(?,?,?,?,?)", rows)


def _actions():
    with closing(core.connect()) as conn:
        return [tuple(r) for r in conn.execute("SELECT job_id, action, actor FROM actions ORDER BY id")]


def _message(mid, company, title, outcome, *, from_addr=FORWARDER, sender="recruiter@mailer.example",
             offset=0, sent="Mon, 02 Mar 2026 12:00:00 +0000", html=False, original=True):
    subject = f"{company} — {title}"
    text = (f"{sender}\n{outcome}" if not original else
            f"---------- Forwarded message ---------\nFrom: Recruiter <{sender}>\n"
            f"Date: {sent}\nSubject: {subject}\nTo: Candidate\n\n{outcome}")
    if html:
        from html import escape
        text = '<div class="gmail_quote_container">' + '<br>'.join(map(escape, text.splitlines())) + '</div>'
    return {"id": mid, "internalDate": str(int((NOW + timedelta(minutes=offset)).timestamp() * 1000)),
            "payload": {"headers": [{"name": "From", "value": f"Candidate <{from_addr}>"},
                                    {"name": "Subject", "value": f"FW: {subject}"}],
                        "mimeType": "text/html" if html else "text/plain",
                        "body": {"data": base64.urlsafe_b64encode(text.encode()).decode()}}}


@pytest.fixture
def gmail(env, monkeypatch):
    gmail_inbox.config_path().write_text(f"account: {ACCOUNT}\nforwarder: {FORWARDER}\n")
    monkeypatch.setattr(discover, "gmail_credentials", lambda: object())

    def mock(*items, account=ACCOUNT):
        calls = []
        by_id = {item["id"]: item for item in items}

        def list_page(**kw):
            calls.append(("list", kw))
            ids = list(by_id)
            if kw.get("pageToken") is None and len(ids) > 1:
                data = {"messages": [{"id": ids[0]}], "nextPageToken": "second"}
            else:
                data = {"messages": [{"id": mid} for mid in (ids[1:] if kw.get("pageToken") else ids)]}
            return NS(execute=lambda: data)

        def get_message(**kw):
            calls.append((kw["format"], kw["id"]))
            return NS(execute=lambda: by_id[kw["id"]])

        api = NS(users=lambda: NS(getProfile=lambda **_: NS(execute=lambda: {"emailAddress": account}),
                                   messages=lambda: NS(list=list_page, get=get_message)))
        monkeypatch.setattr("googleapiclient.discovery.build", lambda *a, **kw: api)
        return calls

    return mock


def test_gmail_tracks_clear_updates_from_verified_sender_only(gmail, capsys):
    _jobs(("a", "Acme", "Robotics Engineer", "R-111", "applied"),
          ("b", "Beta", "Test Engineer", "R-222", "applied"),
          ("c", "Cinder", "Controls Intern", "R-333", "applied"))
    calls = gmail(_message("a3", "Acme", "Robotics Engineer", OFFER, offset=-1, html=True),
                  _message("a1", "Acme", "Robotics Engineer", REPLY, offset=-3),
                  _message("a2", "Acme", "Robotics Engineer", INVITE, offset=-2),
                  _message("b1", "Beta", "Test Engineer", REJECT),
                  _message("c1", "Cinder", "Controls Intern", REJECT, from_addr=f"fake+{FORWARDER}"),
                  _message("other", "University", "News", "The winter issue is ready."))
    main(["sync", "inbox", "--source", "gmail", "--dry-run"])
    output = capsys.readouterr().out
    for status in ("responded", "interview", "offer", "rejected"):
        assert f"would record {status}" in output
    assert _actions() == []
    assert not (core.OUT / "gmail_inbox_review.md").exists()
    result = gmail_inbox.scan()
    assert result["screened"] == 5
    assert [x["outcome"] for x in result["recorded"]] == ["responded", "interview", "offer", "rejected"]
    assert _actions() == [("a", "responded", "gmail"), ("a", "interview", "gmail"),
                          ("a", "offer", "gmail"), ("b", "rejected", "gmail")]
    assert result["review"] == []
    assert ("metadata", "c1") in calls and ("full", "c1") not in calls
    lists = [kwargs for kind, kwargs in calls if kind == "list"]
    assert all(x["q"].startswith(f"from:{FORWARDER} after:") for x in lists)
    assert lists[1]["pageToken"] == "second"
    assert not gmail_inbox.scan()["recorded"]


def test_gmail_does_not_write_ambiguous_or_unverified_updates(gmail):
    _jobs(("a1", "Acme", "Robotics Engineer", "A-111", "applied"),
          ("a2", "Acme", "Robotics Engineer", "A-222", "applied"),
          ("b", "Beta", "Test Engineer", "B-222", "offer"))
    gmail(_message("ambig", "Acme", "Robotics Engineer", REJECT),
          _message("verified", "Acme", "Robotics Engineer A-111", REJECT),
          _message("no-headers", "Acme", "Robotics Engineer", REJECT, original=False),
          _message("old", "Beta", "Test Engineer", REJECT),
          _message("weak", "Beta", "Test Engineer", "Unfortunately the position has been filled."))
    result = gmail_inbox.scan()
    assert _actions() == [("a1", "rejected", "gmail")]
    assert {x["id"] for x in result["review"]} == {"ambig", "no-headers", "old", "weak"}
    path = core.OUT / "gmail_inbox_review.md"
    saved = path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600 and REJECT not in saved
    gmail_inbox.scan()
    assert path.read_text() == saved


def test_gmail_ignores_nested_quoted_rejection(gmail):
    _jobs(("a", "Acme", "Robotics Engineer", "R-111", "applied"))
    gmail(_message("quoted", "Acme", "Robotics Engineer", f"{INVITE}\n\nOn Tue, Recruiter wrote:\n> {REJECT}"))
    assert [x["outcome"] for x in gmail_inbox.scan()["recorded"]] == ["interview"]


def test_gmail_does_not_overwrite_manual_stages_with_old_forwards(gmail):
    _jobs(("a", "Acme", "Robotics Engineer", "R-111", "applied"))
    tracker.record_outcome("a", "interview")
    gmail(_message("old", "Acme", "Robotics Engineer", REJECT))
    result = gmail_inbox.scan()
    assert result["recorded"] == []
    assert "postdates" in result["review"][0]["reason"]
    assert _actions() == [("a", "interview", "me")]


def test_gmail_checks_authorized_account_before_reading_mail(gmail):
    calls = gmail(account="another@gmail.com")
    with pytest.raises(core.JobbotError, match="wrong account"):
        gmail_inbox.scan(dry_run=True)
    assert not calls


@pytest.mark.parametrize("text", ["We are happy to offer you interview preparation resources.",
                                  "If we would like to offer you the position, we will follow up.",
                                  "We are not ready to offer you the position.",
                                  "Thank you for applying. We received your application.",
                                  "We will not be moving forward with the interview scheduled for Friday."])
def test_gmail_does_not_promote_non_offers_or_acknowledgments(text):
    assert not gmail_inbox._classify("Update", text)[0]
