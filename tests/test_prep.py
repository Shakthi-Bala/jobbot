import pytest

from agents import core, prep, tracker
from agents.schemas import InterviewPrep


def fixture(fact):
    return InterviewPrep.model_validate({
        "summary": "Perception role.",
        "likely_questions": [
            {"question": "Walk me through your VIO work.", "posting_quote": "visual-inertial odometry",
             "answer_outline": ["What you built"], "fact_ids": [fact, "F999"]},
            {"question": "Why us?", "posting_quote": "a quote the posting never says",
             "answer_outline": ["Team mission"], "fact_ids": []}],
        "stories": [
            {"title": "Real story", "situation": "s", "task": "t", "action": "a", "result": "r",
             "fact_ids": [fact], "use_for": ["ownership"]},
            {"title": "Invented story", "situation": "s", "task": "t", "action": "a", "result": "won 3 awards",
             "fact_ids": ["F998"], "use_for": []}],
        "gaps": [{"gap": "FPGA", "honest_answer": "No direct experience; adjacent embedded work.", "fact_ids": []}],
        "technical_topics": [{"topic": "ROS 2", "posting_quote": "ROS 2", "review": ["executors"]}],
        "questions_to_ask": ["What does the first project look like?"],
        "verify_before": ["Interviewer backgrounds"]})


def test_requires_an_interview_unless_forced(job):
    with pytest.raises(core.JobbotError, match="no interview recorded"):
        prep.build(core.connect(), job["id"])


def test_prep_enforces_evidence_and_writes_packet(job, monkeypatch):
    fact = core.load_profile()["facts"][0]["id"]
    seen = {}

    def fake(role, system, user, schema):
        seen["user"], seen["system"] = user, system
        return fixture(fact)
    monkeypatch.setattr(core, "llm_json", fake)
    conn = core.connect()
    core.record_action(conn, job["id"], "me", "applied")
    tracker.record_outcome(job["id"], "interview")
    path = prep.run(job["id"])
    text = path.read_text()
    assert "STAR" in seen["system"] and "sent_resume" in seen["user"]
    assert "F999" not in text and "Invented story" not in text and "Real story" in text
    assert "a quote the posting never says" not in text and '> Posting: "visual-inertial odometry"' in text
    assert "- **FPGA:** No direct experience; adjacent embedded work. *(no cited evidence" in text
    assert "- [ ] Interviewer backgrounds" in text and path.parent == core.job_dir(job["id"])


def test_manual_mode_queues_a_task(job, monkeypatch):
    monkeypatch.setenv("JOBBOT_MODE", "manual")
    with pytest.raises(core.ManualTaskPending):
        prep.run(job["id"], force=True)
    assert any("InterviewPrep" in p.read_text() for p in core.pending_tasks())
