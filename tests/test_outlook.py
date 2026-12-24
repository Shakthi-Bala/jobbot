import json
import time

import httpx
import pytest

from agents import core, outlook

REJECT = "Thank you for applying. Unfortunately, we have decided to move forward with other candidates."
NEUTRAL = "Thanks for applying! We received your application and will be in touch."


def _jobs(rows):
    conn = core.connect()
    for jid, company, title, status in rows:
        conn.execute("INSERT INTO jobs (id, company, title, status) VALUES (?,?,?,?)", (jid, company, title, status))
    conn.commit()
    conn.close()


def _status(jid):
    conn = core.connect()
    try:
        return core.get_job(conn, jid)["status"]
    finally:
        conn.close()


def _setup(scope="https://graph.microsoft.com/Mail.Read offline_access"):
    (core.DATA / "outlook.yaml").write_text("client_id: test-client\n")
    outlook.token_path().write_text(json.dumps(
        {"access_token": "tok", "refresh_token": "r", "expires_at": time.time() + 3600, "scope": scope}))


def _mailbox(messages, requests):
    """Fake Graph: messages are (id, sender name, address, subject, body)."""
    def handler(request: httpx.Request):
        requests.append(request)
        path = request.url.path
        if path.endswith("/messages"):
            return httpx.Response(200, json={"value": [
                {"id": m[0], "subject": m[3], "receivedDateTime": "2026-12-20T10:00:00Z",
                 "from": {"emailAddress": {"name": m[1], "address": m[2]}}} for m in messages]})
        mid = path.rsplit("/", 1)[-1]
        body = next(m[4] for m in messages if m[0] == mid)
        return httpx.Response(200, json={"body": {"contentType": "text", "content": body}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_records_clear_rejection_and_never_writes_or_opens_unrelated_mail(env):
    _setup()
    _jobs([("j1", "Waymo", "Machine Learning Engineer", "applied"),
           ("j2", "Figure AI", "Perception Engineer", "applied"),
           ("j3", "Zoox", "Planner Engineer", "scored")])
    requests = []
    client = _mailbox([
        ("m1", "Waymo Hiring Team", "no-reply@us.greenhouse-mail.io", "Your application to Waymo", REJECT),
        ("m2", "Mom", "mom@example.com", "Dinner on Sunday", "unfortunately I must cancel the position"),
        ("m3", "Zoox", "no-reply@zoox.com", "Zoox update", REJECT),
        ("m4", "Figure", "careers@figure.ai", "Thanks for applying", NEUTRAL),
    ], requests)
    r = outlook.scan(client=client)
    assert [x["job_id"] for x in r["recorded"]] == ["j1"]
    assert _status("j1") == "rejected" and _status("j2") == "applied" and _status("j3") == "scored"
    assert {req.method for req in requests} == {"GET"}
    opened = {req.url.path.rsplit("/", 1)[-1] for req in requests if not req.url.path.endswith("/messages")}
    assert opened == {"m1", "m4"}          # personal and unapplied-company mail bodies are never fetched
    listing = next(req for req in requests if req.url.path.endswith("/messages"))
    assert "body" not in listing.url.params["$select"]
    assert outlook.cursor_path().exists()
    assert "outlook" in core.DECISIONS_PATH.read_text()


def test_ambiguous_or_weak_rejections_go_to_review_not_tracker(env):
    _setup()
    _jobs([("a1", "Anduril", "Robotics Software Engineer", "applied"),
           ("a2", "Anduril", "Perception Engineer", "applied"),
           ("b1", "Medra", "Software Engineer", "applied")])
    client = _mailbox([
        ("m1", "Anduril Recruiting", "no-reply@anduril.com", "Update on your application", REJECT),
        ("m2", "Medra", "jobs@medra.ai", "Your application", "Unfortunately the interview time moved."),
    ], [])
    r = outlook.scan(client=client)
    assert r["recorded"] == []
    assert {_status(j) for j in ("a1", "a2", "b1")} == {"applied"}
    review = (core.OUT / "inbox_review.md").read_text()
    assert "a1" in review and "a2" in review and "b1" in review
    outlook.scan(client=client)              # rescans do not duplicate review entries
    assert (core.OUT / "inbox_review.md").read_text().count("<!-- m1 -->") == 1


def test_title_in_email_picks_one_of_several_jobs_at_a_company(env):
    _setup()
    _jobs([("a1", "Anduril", "Robotics Software Engineer", "applied"),
           ("a2", "Anduril", "Perception Engineer", "interview")])
    client = _mailbox([("m1", "Anduril", "no-reply@anduril.com", "Perception Engineer at Anduril", REJECT)], [])
    assert [x["job_id"] for x in outlook.scan(client=client)["recorded"]] == ["a2"]


def test_dry_run_records_nothing(env):
    _setup()
    _jobs([("j1", "Waymo", "ML Engineer", "applied")])
    client = _mailbox([("m1", "Waymo", "x@waymo.com", "Waymo", REJECT)], [])
    r = outlook.scan(client=client, dry_run=True)
    assert len(r["recorded"]) == 1 and _status("j1") == "applied" and not outlook.cursor_path().exists()


@pytest.mark.parametrize("scope", ["Mail.Read Mail.Send", "Mail.ReadWrite", "Mail.Read Mail.Send.Shared"])
def test_refuses_tokens_that_could_send_or_modify_mail(env, scope):
    _setup(scope)
    _jobs([("j1", "Waymo", "ML Engineer", "applied")])
    with pytest.raises(core.JobbotError, match="read-only"):
        outlook.scan(client=_mailbox([], []))


def test_scheduled_scan_never_starts_interactive_sign_in(env):
    (core.DATA / "outlook.yaml").write_text("client_id: test-client\n")
    with pytest.raises(outlook.AuthRequired, match="outlook-auth"):
        outlook.scan(client=_mailbox([], []))


def test_device_sign_in_requests_only_read_scope_and_saves_private_token(env):
    (core.DATA / "outlook.yaml").write_text("client_id: test-client\n")
    posts = []
    def handler(request):
        posts.append(dict(httpx.QueryParams(request.content.decode())))
        if request.url.path.endswith("/devicecode"):
            return httpx.Response(200, json={"device_code": "d", "user_code": "U", "message": "go",
                                             "verification_uri": "https://microsoft.com/devicelogin"})
        if len(posts) == 2:
            return httpx.Response(400, json={"error": "authorization_pending"})
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600,
                                         "scope": "https://graph.microsoft.com/Mail.Read"})
    outlook.authorize(outlook.load_config(), client=httpx.Client(transport=httpx.MockTransport(handler)),
                      sleep=lambda s: None)
    assert posts[0]["scope"] == "https://graph.microsoft.com/Mail.Read offline_access"
    assert outlook.token_path().stat().st_mode & 0o777 == 0o600


def test_classifier_phrases():
    assert outlook.classify("Update", "we will not be moving forward with your application") == "strong"
    assert outlook.classify("Update", "We regret to inform you that the position has been filled.") == "strong"
    assert outlook.classify("Next steps", "We'd love to move forward with you to the onsite!") == ""
    assert outlook.classify("Update", "Unfortunately we must reschedule regarding the role") == "weak"
