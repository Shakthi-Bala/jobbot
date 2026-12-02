"""SimplifyJobs lists as a discovery source, and location matching across many listings."""
import json

import pytest

from agents import core, discover, simplify


@pytest.mark.parametrize("location, wanted, expected", [
    ("Boston, MA", "Boston, MA", True),
    ("Cambridge, UK", "Cambridge, MA", False),
    ("Cambridge, England", "Cambridge, MA", False),
    ("Portland, ME", "Portland, OR", False),
    ("Austin, TX", "Boston, MA", False),
    ("Boston, Massachusetts, United States; Remote U.S.", "Boston, MA", True),
    ("Washington, D.C.", "Washington, DC", True),
    ("Mountain View, California (HQ)", "Mountain View, CA", True),
    ("Mountain View, CA USA; San Francisco, CA USA", "San Francisco, CA", True),
    ("San Francisco || Oakland, CA", "San Francisco, CA", True),
    ("Hybrid- Any Office (Fremont, CA, Salem, OR, or Pittsburgh, PA)", "Salem, OR", True),
    ("Austin, Texas & Sunnyvale, California", "Austin, TX", True),
    ("US, San Diego, CA", "San Diego, CA", True),
    ("New York City, NY, USA", "New York, NY", True),
    ("San Francisco", "San Francisco, CA", True),
    ("Remote U.S.", "Remote US", True),
    ("Remote - US", "Remote US", True),
    ("Remote", "Remote US", True),
    ("Pittsburgh, PA or Remote", "Remote US", True),
    ("Remote in USA; Remote in UK", "Remote US", True),
    ("Remote in Canada", "Remote US", False),
    ("Remote (Canada)", "Remote US", False),
    ("London, UK", "Remote US", False),
])
def test_location_matches(location, wanted, expected):
    assert discover.location_matches(location, wanted) is expected


TARGETS = {"titles": ["Perception Engineer"], "include_keywords": ["SLAM"],
           "exclude_keywords": ["Senior"], "locations": ["Boston, MA", "Remote US"]}
NOW = 1_800_000_000


def listing(**kw):
    base = {"active": True, "is_visible": True, "company_name": "Example Robotics",
            "title": "Perception Engineer", "locations": ["Boston, MA"], "category": "AI/ML/Data",
            "url": "https://jobs.lever.co/example/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b?utm_source=Simplify",
            "date_posted": NOW - 86400, "sponsorship": "Other"}
    return base | kw


def test_candidates_filter_state_age_category_and_targets():
    listings = [listing(), listing(active=False), listing(is_visible=False),
                listing(date_posted=NOW - 40 * 86400), listing(category="Quant"),
                listing(title="Senior Perception Engineer"), listing(locations=["Cambridge, UK"]),
                listing(title="SLAM Engineer", locations=["Remote in USA"], date_posted=NOW)]
    found = simplify.candidates(listings, TARGETS, {"max_age_days": 30, "categories": ["AI/ML/Data"]}, now=NOW)
    assert [j["title"] for j in found] == ["SLAM Engineer", "Perception Engineer"]   # newest first
    assert "utm_source" not in found[1]["url"]


def test_run_fetches_ats_postings_and_lists_the_rest(env, monkeypatch):
    workday = listing(title="SLAM Engineer", url="https://acme.wd5.myworkdayjobs.com/Ext/job/Boston/SLAM_R1",
                      sponsorship="U.S. Citizenship is Required")
    monkeypatch.setattr(simplify, "fetch_listings", lambda repo: [listing(), workday])
    fetched = []

    def fetch(url):
        fetched.append(url)
        return {"company": "example", "title": "Perception Engineer", "location": "Boston, MA",
                "req_id": "0f1e2d3c", "url": url, "source": "lever", "raw_text": "Build SLAM.", "raw_html": ""}
    monkeypatch.setattr(discover, "fetch_by_url", fetch)
    conn = core.connect()
    cfg = {"lists": ["new_grad"]}
    dry = simplify.run(conn, TARGETS, cfg=cfg, dry_run=True)
    assert (dry["matched"], dry["manual"], fetched) == (2, 1, [])
    r = simplify.run(conn, TARGETS, cfg=cfg)
    assert len(r["new_ids"]) == 1 and len(fetched) == 1
    row = core.get_job(conn, r["new_ids"][0])
    assert (row["company"], row["source"]) == ("Example Robotics", "simplify")
    note = r["manual_path"].read_text()
    assert "SLAM Engineer" in note and "U.S. Citizenship is Required" in note and "add-jd" in note
    assert r["manual_path"].is_relative_to(core.OUT)
    again = simplify.run(conn, TARGETS, cfg=cfg)                 # known postings are not refetched
    assert again["new_ids"] == [] and len(fetched) == 1


def test_fetch_listings_reuses_cache_on_not_modified(env, monkeypatch):
    calls = []

    class Response:
        def __init__(self, status, body="", etag=None):
            self.status_code, self.text, self.headers = status, body, {"etag": etag} if etag else {}

        def raise_for_status(self):
            pass

        def json(self):
            return json.loads(self.text)

    def get(url, headers, **kw):
        calls.append(headers.get("If-None-Match"))
        return Response(200, json.dumps([listing()]), '"v1"') if len(calls) == 1 else Response(304)
    monkeypatch.setattr(simplify.httpx, "get", get)
    assert simplify.fetch_listings("SimplifyJobs/New-Grad-Positions")[0]["title"] == "Perception Engineer"
    assert simplify.fetch_listings("SimplifyJobs/New-Grad-Positions")[0]["title"] == "Perception Engineer"
    assert calls == [None, '"v1"']


def test_config_and_list_names(env):
    (core.DATA / "companies.yaml").write_text("companies: []\nsimplify:\n  lists: [new_grad]\n")
    assert simplify.config() == {"lists": ["new_grad"]}
    assert simplify.repo_for("new_grad") == "SimplifyJobs/New-Grad-Positions"
    assert simplify.repo_for("Someone/Other-List") == "Someone/Other-List"
    with pytest.raises(core.JobbotError):
        simplify.repo_for("nonsense")
    (core.DATA / "companies.yaml").write_text("companies: []\n")
    assert simplify.config() == {}


LEVER = "https://jobs.lever.co/example/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"


def _track(conn, url, source="simplify", title="Perception Engineer"):
    job = {"company": "Example Robotics", "title": title, "location": "Boston, MA", "url": url,
           "source": source, "raw_text": "Build SLAM.", "raw_html": ""}
    return discover.upsert_jobs(conn, [job], targets={}, parse=False)[0]


def test_closed_or_missing_listings_close_tracked_jobs(env, monkeypatch):
    conn = core.connect()
    listed_closed = _track(conn, LEVER)
    dropped = _track(conn, "https://jobs.lever.co/example/aaaaaaaa-0000-0000-0000-000000000000", title="B")
    workday = "https://acme.wd5.myworkdayjobs.com/Ext/job/Boston/SLAM_R1"
    manual = _track(conn, workday, source="manual", title="C")
    other = _track(conn, "https://boards.greenhouse.io/x/jobs/1", source="greenhouse", title="D")
    applied = _track(conn, "https://jobs.lever.co/example/bbbbbbbb-0000-0000-0000-000000000000", title="E")
    conn.execute("UPDATE jobs SET status='applied' WHERE id=?", (applied,))
    conn.commit()
    still_live = _track(conn, "https://jobs.lever.co/example/dddddddd-0000-0000-0000-000000000000", title="F")
    monkeypatch.setattr(simplify, "fetch_listings", lambda repo: [
        listing(active=False, url=LEVER + "?utm_source=Simplify"),
        listing(active=False, url=workday + "?ref=x"),
        listing(active=False, url="https://jobs.lever.co/example/dddddddd-0000-0000-0000-000000000000")])
    dry = simplify.run(conn, TARGETS, cfg={"lists": ["new_grad"]}, dry_run=True)
    assert set(dry["closed"]) == {listed_closed, dropped, manual, applied, still_live}
    assert core.get_job(conn, listed_closed)["active"] == 1          # dry run changes nothing
    monkeypatch.setattr(discover, "fetch_by_url", lambda url: {} if "dddd" in url else None)
    simplify.run(conn, TARGETS, cfg={"lists": ["new_grad"]})
    assert core.get_job(conn, still_live)["active"] == 1             # Simplify alone never closes a live ATS posting
    status = {j: (core.get_job(conn, j)["status"], core.get_job(conn, j)["active"])
              for j in (listed_closed, dropped, manual, other, applied)}
    assert status[listed_closed] == status[dropped] == status[manual] == ("closed", 0)
    assert status[other] == ("discovered", 1)                       # not a Simplify job, not listed
    assert status[applied] == ("applied", 0)                        # your outcome is kept


def test_failed_list_never_closes_by_absence(env, monkeypatch):
    conn = core.connect()
    jid = _track(conn, LEVER)

    def fetch(repo):
        if repo.endswith("Internships"):
            raise simplify.httpx.ConnectError("down")
        return [listing(title="Other", url="https://jobs.lever.co/example/cccccccc-0000-0000-0000-000000000000")]
    monkeypatch.setattr(simplify, "fetch_listings", fetch)
    monkeypatch.setattr(discover, "fetch_by_url", lambda url: None)
    simplify.run(conn, TARGETS, cfg={"lists": ["new_grad", "internships"]})
    assert core.get_job(conn, jid)["active"] == 1


def test_gone_posting_closes_and_returning_listing_reopens(env, monkeypatch):
    conn = core.connect()
    jid = _track(conn, LEVER)
    conn.execute("UPDATE jobs SET last_verified='2000-01-01T00:00:00+00:00' WHERE id=?", (jid,))
    conn.commit()
    monkeypatch.setattr(simplify, "fetch_listings", lambda repo: [listing()])
    monkeypatch.setattr(discover, "fetch_by_url", lambda url: None)
    r = simplify.run(conn, TARGETS, cfg={"lists": ["new_grad"]})
    assert r["closed"] == [jid] and core.get_job(conn, jid)["status"] == "closed"
    live = {"company": "x", "title": "Perception Engineer", "location": "Boston, MA", "req_id": None,
            "url": LEVER, "source": "lever", "raw_text": "Build SLAM.", "raw_html": ""}
    monkeypatch.setattr(discover, "fetch_by_url", lambda url: dict(live))
    simplify.run(conn, TARGETS, cfg={"lists": ["new_grad"]})
    row = core.get_job(conn, jid)
    assert (row["active"], row["status"]) == (1, "discovered")


def test_suggest_boards_ranks_unconfigured_ats_boards(env, monkeypatch):
    (core.DATA / "companies.yaml").write_text(
        "companies:\n  - {name: Example Robotics, ats: lever, slug: example}\n"
        "  - {name: Moved Co, ats: lever, slug: movedco}\nsimplify:\n  lists: [new_grad]\n")
    gh = "https://boards.greenhouse.io/newco/jobs/{}"
    monkeypatch.setattr(simplify, "fetch_listings", lambda repo: [
        listing(),                                                         # configured board: ignored
        listing(company_name="NewCo", url=gh.format(1)),
        listing(company_name="NewCo", url=gh.format(2), title="Accountant"),
        listing(company_name="NewCo", url=gh.format(3), active=False),     # closed: ignored
        listing(company_name="Moved Co", url="https://jobs.ashbyhq.com/moved/" + "a" * 8 + "-0000-0000-0000-" + "0" * 12,
                title="Accountant"),
        listing(company_name="Other", url="https://acme.wd5.myworkdayjobs.com/x"),   # not an ATS board
    ])
    found = simplify.suggest_boards(core.connect(), TARGETS)
    assert [(b["slug"], b["open"], b["matching"]) for b in found] == [("moved", 1, 0), ("newco", 2, 1)]
    assert found[0]["moved_from"] == "lever/movedco" and found[1]["moved_from"] is None
    assert simplify.board_yaml(found[1]) == '  - {name: "NewCo", ats: greenhouse, slug: newco}'


def test_brief_closure_keeps_skip_fit_and_stage(env, monkeypatch):
    conn = core.connect()
    skipped, shortlisted = _track(conn, LEVER), _track(conn, LEVER.replace("0f1e", "1f1e"), title="B")
    for jid, status in ((skipped, "skipped"), (shortlisted, "shortlisted")):
        conn.execute("INSERT INTO fit (job_id, score, decision) VALUES (?, 60, 'skip')", (jid,))
        conn.execute("UPDATE jobs SET status=? WHERE id=?", (status, jid))
    conn.commit()
    for jid in (skipped, shortlisted):
        discover.close_posting(conn, jid, "gone")
    assert core.get_job(conn, skipped)["status"] == "closed"
    for url in (LEVER, LEVER.replace("0f1e", "1f1e")):
        discover.upsert_jobs(conn, [{"company": "Example Robotics", "title": "x", "location": "Boston, MA",
                                     "url": url, "source": "simplify", "raw_text": "Build SLAM.",
                                     "raw_html": ""}], targets={}, parse=False)
    assert core.get_job(conn, skipped)["status"] == "skipped"
    assert core.get_job(conn, shortlisted)["status"] == "shortlisted"
    assert conn.execute("SELECT COUNT(*) FROM fit").fetchone()[0] == 2


def test_board_poll_deactivates_adopted_rows_by_url(env):
    conn = core.connect()
    adopted = _track(conn, LEVER, source="alert_email")                       # slug-spelled company, not a board row
    conn.execute("UPDATE jobs SET company='example' WHERE id=?", (adopted,))
    career = _track(conn, "https://careers.example.com/jobs?gh_jid=5", source="greenhouse", title="C")
    other = _track(conn, "https://jobs.lever.co/elsewhere/" + LEVER.rsplit("/", 1)[1].replace("0f", "9f"), title="D")
    conn.commit()
    assert discover.mark_missing_inactive(conn, "Example Robotics", set(), ("lever", "example", "us")) == 1
    assert core.get_job(conn, adopted)["active"] == 0 and core.get_job(conn, other)["active"] == 1
    assert discover.mark_missing_inactive(conn, "Example Robotics", set(), ("greenhouse", "example", "us")) == 1
    assert core.get_job(conn, career)["active"] == 0


@pytest.mark.parametrize("url, expected", [
    ("https://jobs.lever.co/x/abc?utm_source=Simplify&ref=Simplify", "https://jobs.lever.co/x/abc"),
    ("https://careers.acme.com/job?gh_jid=12&utm_source=Simplify", "https://careers.acme.com/job?gh_jid=12"),
    ("https://acme.com/c?pid=9&ref=x#apply", "https://acme.com/c?pid=9"),
])
def test_clean_url_keeps_identifying_parameters(url, expected):
    assert simplify.clean_url(url) == expected


def test_career_site_listings_stay_distinct(env):
    listings = [listing(url="https://careers.acme.com/job?gh_jid=1&utm_source=Simplify"),
                listing(url="https://careers.acme.com/job?gh_jid=2&utm_source=Simplify")]
    found = simplify.candidates(listings, TARGETS, {}, now=NOW)
    assert len({simplify._key(j["url"]) for j in found}) == 2
