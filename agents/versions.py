"""Résumé version per job: which role-family one-pager (perception, RL, robotics software,
ML) suits the posting. Plain keyword scoring, no AI; you can override it.

    python jobbot.py version JOB_ID              show the choice and why
    python jobbot.py version JOB_ID rl           override (kept through re-scoring)
    python jobbot.py version JOB_ID auto         drop the override
    python jobbot.py version --all               fill in jobs that have none yet

Fit scoring assigns it automatically. `master --for JOB_ID` renders that one-pager, and
the weekly review reports outcomes by version.
"""
from __future__ import annotations

import re

from . import core

FAMILIES = ("perception", "rl", "robotics_swe", "ml")
LABELS = {"perception": "Perception / Computer Vision", "rl": "Reinforcement / Robot Learning",
          "robotics_swe": "Robotics Software / Autonomy", "ml": "Machine Learning Engineering"}
KEYWORDS = {
    "perception": ["perception", "computer vision", "vision", "slam", "vio", "visual inertial", "odometry",
                   "depth estimation", "3d reconstruction", "point cloud", "point clouds", "lidar", "camera",
                   "cameras", "sensor fusion", "object detection", "segmentation", "tracking", "calibration",
                   "mapping", "localization", "state estimation", "nerf", "gaussian splatting", "occupancy"],
    "rl": ["reinforcement learning", "rl", "robot learning", "imitation learning", "policy learning",
           "policies", "sim2real", "sim to real", "behavior cloning", "diffusion policy", "vla",
           "vision language action", "reward", "learning from demonstration", "teleoperation",
           "embodied ai", "dexterous manipulation"],
    "robotics_swe": ["robotics software", "ros", "ros 2", "ros2", "autonomy", "motion planning", "planning",
                     "controls", "control systems", "embedded", "real time", "c++", "navigation", "middleware",
                     "gazebo", "isaac sim", "simulation", "hardware integration", "firmware", "drivers",
                     "kinematics", "trajectory"],
    "ml": ["machine learning", "ml", "deep learning", "pytorch", "training", "inference", "mlops",
           "ml infrastructure", "llm", "llms", "large language model", "transformer", "transformers",
           "model serving", "distributed training", "recommendation", "data pipelines", "fine tuning"],
}
TITLE_WEIGHT = 10


def _count(term: str, text: str) -> int:
    return len(re.findall(rf"(?<![\w+]){re.escape(term)}(?![\w+])", text))


def _norm(text: str) -> str:
    return re.sub(r"[-_/]", " ", (text or "").lower())


def classify(title: str, text: str) -> dict:
    """{'family', 'scores', 'reasons'}; ties go to the earlier family in FAMILIES."""
    t, body = _norm(title), _norm(text)
    scores, reasons = {}, {}
    for fam, terms in KEYWORDS.items():
        hits = {term: TITLE_WEIGHT * _count(term, t) + min(_count(term, body), 3) for term in terms}
        hits = {k: v for k, v in hits.items() if v}
        scores[fam] = sum(hits.values())
        reasons[fam] = sorted(hits, key=lambda term: hits[term], reverse=True)[:4]
    family = max(FAMILIES, key=lambda f: (scores[f], -FAMILIES.index(f)))
    return {"family": family, "scores": scores, "reasons": reasons[family]}


def assign(conn, job_id: str) -> str:
    """Set the automatic choice unless you overrode it. Returns the job's version."""
    job = core.get_job(conn, job_id)
    if job["resume_family_source"] == "manual" and job["resume_family"]:
        return job["resume_family"]
    family = classify(job["title"], job["raw_text"] or "")["family"]
    conn.execute("UPDATE jobs SET resume_family=?, resume_family_source='auto' WHERE id=?", (family, job_id))
    conn.commit()
    return family


def override(conn, job_id: str, family: str) -> str:
    if family == "auto":
        conn.execute("UPDATE jobs SET resume_family_source='auto' WHERE id=?", (job_id,))
        conn.commit()
        return assign(conn, job_id)
    if family not in FAMILIES:
        raise core.JobbotError(f"Unknown version {family!r}; choose from {', '.join(FAMILIES)} or auto")
    core.get_job(conn, job_id)
    conn.execute("UPDATE jobs SET resume_family=?, resume_family_source='manual' WHERE id=?", (family, job_id))
    conn.commit()
    core.log_decision("versions", job_id, "override", family)
    return family


def fill_missing(conn) -> int:
    ids = [r["id"] for r in conn.execute("SELECT id FROM jobs WHERE resume_family IS NULL")]
    for jid in ids:
        assign(conn, jid)
    return len(ids)
