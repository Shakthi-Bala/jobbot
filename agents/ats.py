"""Literal posting-terminology diagnostic, as code (no AI).

Each posting keyword lands in one of three buckets:
  in_resume        the rendered PDF contains the term or a recognized variant
  fixable          profile wording supports it, but literal resume wording omits it
  gap              this matcher found no support; assess the source before claiming it

score     = in_resume / total
max_score = (in_resume + fixable) / total

These are matcher-specific fractions, not an employer's score or cutoff. Missing
terminology is not necessarily missing capability; do not add terms mechanically.
"""
from __future__ import annotations

import json
import re

from . import core

# Spelling variants recognized by this matcher (used everywhere).
FORMAT_VARIANTS = {
    "sim to real": ["sim2real", "sim-to-real"],
    "isaac lab": ["isaaclab"],
    "ros 2": ["ros2"],
}
# Same skill, different words. Used only to decide whether the PROFILE proves a keyword;
# the resume-side diagnostic deliberately counts only literal/format variants.
EQUIVALENTS = {
    "sim to real": ["simulation to real"],
    "reinforcement learning": ["rl"],
    "isaac lab": ["isaac sim"],
    "isaac sim": ["isaac lab"],          # Isaac Lab is built on Isaac Sim
    "computer vision": ["cv"],
    "machine learning": ["ml"],
    "state estimation": ["visual-inertial odometry", "visual inertial odometry", "ukf"],
    "visual odometry": ["visual-inertial odometry", "visual inertial odometry", "stereo vio"],
    "3d reconstruction": ["structure from motion", "geometric reconstruction"],
    "3d geometry": ["camera geometry", "triangulation", "pnp"],
    "3d vision": ["3d perception", "depth estimation", "3d localization"],
    "reward shaping": ["reward design"],
    "parallel rollouts": ["parallel training", "massively parallel simulation", "parallel environments"],
    "flying robots": ["drone", "drones"],
    "uas": ["drone", "drones"],
    "kinematics": ["inverse kinematics", "ik"],
    "controls": ["control", "control barrier functions"],
}


def _norm(text: str) -> str:
    return " " + core.normalize(text) + " "


def mentions(keyword: str, text: str, equivalents: bool = False) -> bool:
    """Whole-word, punctuation-insensitive match, with symbol-safe handling of C++/C#.
    equivalents=True also accepts other words for the same skill (profile side only)."""
    kw = keyword.strip()
    if not kw:
        return False
    if re.search(r"[+#]", kw):  # "C++" would normalize to "c" and match everything
        if kw.casefold() == "c++":
            # A language standard is evidence of C++; avoid forcing awkward
            # duplicate spellings such as "C++ (C++17)" into the resume.
            return re.search(r"(?<![\w+#])c\+\+(?:98|03|11|14|17|20|23|26)?(?![\w+#])",
                             text.lower()) is not None
        return re.search(rf"(?<![\w+#]){re.escape(kw.lower())}(?![\w+#])", text.lower()) is not None
    hay = _norm(text)
    key = core.normalize(kw)
    canonical = next((name for name, values in FORMAT_VARIANTS.items() if key in values), key)
    variants = [kw, canonical] + FORMAT_VARIANTS.get(canonical, [])
    if equivalents:
        variants += EQUIVALENTS.get(canonical, [])
    for variant in variants:
        v = core.normalize(variant)
        if v and (f" {v} " in hay or (" " in v and f" {v.replace(' ', '')} " in hay)):
            return True
    return False


def profile_text(profile: dict) -> str:
    parts = [f.get("text", "") for f in profile.get("facts", [])]
    parts += [s["skill"] for s in profile.get("skills", []) if s.get("evidence")]
    for e in profile.get("education", []):
        parts += [e.get("degree", ""), json.dumps(e.get("thesis", {})), " ".join(e.get("coursework", []))]
    for e in profile.get("experience", []) + profile.get("projects", []):
        parts.append(e.get("title") or e.get("name") or "")
    return "\n".join(parts)


def posting_keywords(job) -> list[str]:
    parsed = json.loads(job["parsed_json"] or "{}")
    seen, out = set(), []
    for k in parsed.get("keywords", []):
        n = core.normalize(k)
        if n and n not in seen:
            seen.add(n)
            out.append(k)
    return out


def classify(keywords: list[str], profile: dict, resume_text: str | None) -> dict:
    ptext = profile_text(profile)
    buckets: dict = {"in_resume": [], "fixable": [], "gap": []}
    for k in keywords:
        if resume_text is not None and mentions(k, resume_text):
            buckets["in_resume"].append(k)
        elif mentions(k, ptext, equivalents=True):
            buckets["fixable"].append(k)
        else:
            buckets["gap"].append(k)
    total = max(1, len(keywords))
    buckets["score"] = round(100 * len(buckets["in_resume"]) / total)
    buckets["max_score"] = round(100 * (len(buckets["in_resume"]) + len(buckets["fixable"])) / total)
    buckets["total"] = len(keywords)
    return buckets


def score_packet(conn, job_id: str, d) -> dict:
    """Score the rendered resume PDF in packet folder d; writes d/ats.json."""
    import sys
    sys.path.insert(0, str(core.ROOT))
    from checks._lib import pdf_text
    job = core.get_job(conn, job_id)
    text = pdf_text(d / "resume.pdf") if (d / "resume.pdf").exists() else ""
    result = classify(posting_keywords(job), core.load_profile(), text)
    (d / "ats.json").write_text(core.dumps(result))
    return result
