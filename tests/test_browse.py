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
