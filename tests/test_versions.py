import pytest

from agents import core, discover, versions


@pytest.mark.parametrize("title, text, family", [
    ("Perception Engineer", "Visual-inertial odometry, SLAM and camera calibration.", "perception"),
    ("Research Engineer, Robot Learning", "Imitation learning and diffusion policy for manipulation.", "rl"),
    ("Robotics Software Engineer", "ROS 2, C++, motion planning and controls on real robots.", "robotics_swe"),
    ("Machine Learning Engineer, ML Infrastructure", "Distributed training and model serving in PyTorch.", "ml"),
])
def test_classify(title, text, family):
    assert versions.classify(title, text)["family"] == family


def test_title_outweighs_body():
    body = "We use PyTorch for training. " * 3
    assert versions.classify("Perception Engineer", body)["family"] == "perception"


def test_override_survives_rescoring_and_auto_restores(env):
    conn = core.connect()
    [jid] = discover.upsert_jobs(conn, [{"company": "A", "title": "Perception Engineer", "location": "",
                                         "source": "manual", "raw_text": "SLAM and depth estimation.",
                                         "raw_html": ""}], targets={}, parse=False)
    assert versions.fill_missing(conn) == 1 and core.get_job(conn, jid)["resume_family"] == "perception"
    versions.override(conn, jid, "rl")
    assert versions.assign(conn, jid) == "rl"
    assert core.get_job(conn, jid)["resume_family_source"] == "manual"
    assert versions.override(conn, jid, "auto") == "perception"
    with pytest.raises(core.JobbotError):
        versions.override(conn, jid, "quant")
