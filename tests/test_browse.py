"""Job sites jobbot never fetches: browse pages, board links from saved pages, add_job source."""
import json

import httpx
import pytest

import jobbot
from agents import browse, core, discover, mcp_server


def call(name, **arguments):
    reply = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": name, "arguments": arguments}})
    return reply["result"]["isError"], reply["result"]["content"][0]["text"]


def with_browse(entries):
    path = core.DATA / "companies.yaml"
    path.write_text(path.read_text() + "\nbrowse:\n" + "".join(f"  - {e}\n" for e in entries))


PAGE = """<a href="https://jobs.lever.co/acme/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b?ref=rjb">A</a>
<a href="https://job-boards.greenhouse.io/newco/jobs/123">B</a>
<a href="https://boards.eu.greenhouse.io/eurobot/jobs/9">C</a>
<a href="https://jobs.ashbyhq.com/gone">D</a> https://boards.greenhouse.io/embed/job_board?for=embedded&amp;b=1
https://boards.greenhouse.io/figureai/jobs/55 https://www.dice.com/job-detail/abc"""


def test_board_links_finds_each_ats_board_once():
    found = browse.board_links(PAGE)
    assert set(found) == {("lever", "acme"), ("greenhouse", "newco"), ("greenhouse", "eurobot"),
                          ("ashby", "gone"), ("greenhouse", "embedded"), ("greenhouse", "figureai")}
    assert found[("greenhouse", "eurobot")]["region"] == "eu"


def test_suggest_skips_configured_boards_and_reports_unreadable_ones(env, monkeypatch):
    def fake_board(ats, slug, region="us"):
        if slug == "gone":
            raise httpx.HTTPStatusError("404", request=httpx.Request("GET", "https://x"),
                                        response=httpx.Response(404))
        title = "Robotics Engineer" if slug == "newco" else "Account Executive"
        return [{"company": "NewCo Robotics" if slug == "newco" else slug, "title": title,
                 "location": "Remote", "raw_text": ""}]
    monkeypatch.setattr(discover, "fetch_board", fake_board)
    targets = {"titles": ["Robotics Engineer"], "locations": ["Remote"]}
    found = browse.suggest(PAGE, targets)
    slugs = [b["slug"] for b in found]
    assert "figureai" not in slugs                       # already in companies.yaml
    assert slugs[0] == "newco" and found[0]["name"] == "NewCo Robotics"
    assert found[-1]["slug"] == "gone" and found[-1]["error"] == "HTTPStatusError"


def test_boards_from_file_prints_yaml_lines(env, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(discover, "fetch_board", lambda ats, slug, region="us": [
        {"company": slug, "title": "Robotics Engineer", "location": "Remote", "raw_text": ""}])
    monkeypatch.setattr(core, "load_profile", lambda: {"targets": {"titles": ["Robotics Engineer"]}})
    page = tmp_path / "page.html"
    page.write_text('<a href="https://jobs.lever.co/acme/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b">x</a>')
    jobbot.main(["boards", "--from", str(page)])
    assert '- {name: "acme", ats: lever, slug: acme}' in capsys.readouterr().out


def test_browse_pages_are_validated_and_listed(env, capsys):
    with pytest.raises(core.JobbotError):
        jobbot.cmd_browse(None)
    with_browse(['{name: dice, url: "https://www.dice.com/jobs?q=robotics"}'])
    assert browse.pages() == [{"name": "dice", "url": "https://www.dice.com/jobs?q=robotics"}]
    jobbot.cmd_browse(None)
    assert "dice" in capsys.readouterr().out
    with_browse(['{name: "Bad Name", url: "http://x"}'])
    with pytest.raises(core.JobbotError):
        browse.pages()


def test_add_job_records_a_configured_browse_source(env, monkeypatch):
    monkeypatch.setattr(core, "is_manual", lambda: True)
    with_browse(['{name: dice, url: "https://www.dice.com/jobs?q=robotics"}'])
    error, text = call("pages_to_browse")
    assert not error and json.loads(text)[0]["name"] == "dice"
    desc = "Build perception for mobile robots. " * 20
    assert call("add_job", company="Acme", title="Robotics Engineer", description=desc, source="monster")[0]
    error, text = call("add_job", company="Acme", title="Robotics Engineer", description=desc, source="Dice")
    jid = json.loads(text)["job_id"]
    assert core.connect().execute("SELECT source FROM jobs WHERE id=?", (jid,)).fetchone()["source"] == "dice"


ALERT = """<p><a href="https://www.dice.com/job-detail/1a2b3c4d-0000-1111-2222-333344445555?utm=x">
<b>Robotics Engineer I</b></a> <a href="https://www.dice.com/job-detail/1a2b3c4d-0000-1111-2222-333344445555">View</a>
<a href="https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=abc&amp;refId=1">Perception Engineer</a>
https://www.indeed.com/rc/clk?foo=1&jk=9f8e7d6c5b4a&from=alert
https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Boston-MA/Robotics-Engineer_R123?src=mail
https://job-boards.greenhouse.io/newco/jobs/123 https://www.dice.com/unsubscribe</p>"""


def test_job_page_links_canonicalize_and_keep_link_text():
    found = browse.job_page_links(ALERT)
    assert found == {
        "https://www.dice.com/job-detail/1a2b3c4d-0000-1111-2222-333344445555":
            {"site": "dice", "url": "https://www.dice.com/job-detail/1a2b3c4d-0000-1111-2222-333344445555",
             "title": "Robotics Engineer I"},
        "https://www.linkedin.com/jobs/view/4012345678":
            {"site": "linkedin", "url": "https://www.linkedin.com/jobs/view/4012345678",
             "title": "Perception Engineer"},
        "https://www.indeed.com/viewjob?jk=9f8e7d6c5b4a":
            {"site": "indeed", "url": "https://www.indeed.com/viewjob?jk=9f8e7d6c5b4a", "title": ""},
        "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Boston-MA/Robotics-Engineer_R123":
            {"site": "workday", "url": "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Boston-MA/"
             "Robotics-Engineer_R123", "title": ""}}


def test_alert_queue_accumulates_prunes_and_feeds_mcp_and_reminder(env, monkeypatch):
    monkeypatch.setattr(core, "is_manual", lambda: True)
    conn = core.connect()
    assert browse.queue_alert_links(conn, [ALERT]) == 4
    assert browse.queue_alert_links(conn, [ALERT]) == 0          # a later run keeps, never duplicates
    md, js = browse.alert_queue_paths()
    assert "Robotics Engineer I" in md.read_text()
    items = json.loads(call("postings_to_add")[1])
    assert len(items) == 4 and {i["via"] for i in items} == {"alert_email"}
    assert "4 alert-email job link(s)" in browse.reminder(conn)

    dice = "https://www.dice.com/job-detail/1a2b3c4d-0000-1111-2222-333344445555"
    error, _ = call("add_job", company="Acme", title="Robotics Engineer I", url=dice, source="alert_email",
                    description="Build robot autonomy software. " * 20)
    assert not error and len(browse.alert_queue(conn)) == 3      # added links leave the queue
    old = json.loads(js.read_text())
    for i in old:
        i["first_seen"] = "2000-01-01"
    js.write_text(json.dumps(old))
    assert browse.queue_alert_links(conn, []) == 0 and not js.exists()   # stale links expire


def test_discovery_reports_what_it_does_not_cover(env, monkeypatch, capsys):
    from agents import tracker
    with_browse(['{name: dice, url: "https://www.dice.com/jobs?q=robotics"}'])
    assert "Not covered by this run" in tracker.daily_log([], [])
    assert "job-board-search" in (core.DATA / "daily_log.md").read_text()
    monkeypatch.setattr(discover, "run", lambda **kw: [])
    jobbot.main(["discover", "--no-web"])
    assert "(dice)" in capsys.readouterr().out


def test_alert_bodies_feed_both_ingestion_and_the_queue(env, monkeypatch):
    monkeypatch.setattr(discover, "poll_boards", lambda *a, **k: [])
    monkeypatch.setattr(discover, "gmail_alert_bodies", lambda **kw: [ALERT])
    seen = []
    monkeypatch.setattr(discover, "ingest_urls", lambda conn, urls, *a, **k: seen.extend(urls) or [])
    discover.run(web=False, simplify=False)
    assert seen == ["https://job-boards.greenhouse.io/newco/jobs/123"]
    assert len(browse.alert_queue(core.connect())) == 4
