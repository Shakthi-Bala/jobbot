from agents import core, discover, fit, prescreen

PROFILE = {
    "targets": {"titles": ["Perception Engineer"], "include_keywords": ["SLAM", "ROS 2", "perception"],
                "max_years_experience": 3},
    "skills": [{"skill": "PyTorch", "level": "strong"}, {"skill": "CUDA", "level": "familiar"}],
}


def _job(title, text, parsed=None):
    return {"title": title, "raw_text": text, "parsed_json": parsed}


def test_title_and_keywords_rank_above_unrelated():
    good = prescreen.score(_job("Perception Engineer", "SLAM and ROS 2 with PyTorch."), PROFILE)
    weak = prescreen.score(_job("Account Executive", "Sell software."), PROFILE)
    assert good["score"] > 70 > weak["score"]
    assert any("SLAM" in r for r in good["reasons"])


def test_keywords_are_whole_words():
    r = prescreen.score(_job("Engineer", "We love SLAMMING doors and CUDAx."), PROFILE)
    assert not any("SLAM" in x or "CUDA" in x for x in r["reasons"])


def test_years_penalty_from_text_and_parse():
    base = _job("Perception Engineer", "SLAM, ROS 2.")
    senior = _job("Perception Engineer", "SLAM, ROS 2. 7+ years of industry experience required.")
    assert prescreen.required_years(senior["raw_text"]) == 7
    assert prescreen.score(senior, PROFILE)["score"] == prescreen.score(base, PROFILE)["score"] - 25
    parsed = _job("Perception Engineer", "SLAM, ROS 2.", '{"min_years_experience": 5}')
    assert any("5+ years" in r for r in prescreen.score(parsed, PROFILE)["reasons"])


def test_fit_top_scores_only_best_prescreened(env, monkeypatch):
    conn = core.connect()
    jobs = [{"company": "A", "title": t, "location": "", "source": "manual", "raw_text": txt, "raw_html": ""}
            for t, txt in (("Perception Engineer", "SLAM ROS 2 perception PyTorch"),
                           ("Sales Lead", "quota"), ("Data Clerk", "spreadsheets"))]
    ids = discover.upsert_jobs(conn, jobs, targets={}, parse=False)
    scored = []
    monkeypatch.setattr(fit, "score_job", lambda c, jid, p: scored.append(jid) or {"job_id": jid})
    fit.run(top=1)
    assert scored == [ids[0]]
    ranked = prescreen.rank(conn)
    assert [r["job_id"] for r in ranked][0] == ids[0] and len(ranked) == 3


def test_malformed_values_do_not_crash():
    weird = dict(PROFILE, targets=dict(PROFILE["targets"], max_years_experience="three"))
    for parsed in ("null", "[1, 2]", '{"min_years_experience": "5+"}', "not json"):
        assert prescreen.score(_job("Perception Engineer", "SLAM", parsed), weird)["score"] >= 0
