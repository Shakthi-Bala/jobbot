from checks import lead_bullets

TAGGED = """## Experience
### Graduate Researcher, Lab [X001]
- Built a capture rig. [F047]
- Co-designed a depth camera reaching 3.8% error. [F080]
### Intern, Lab [X005]
- Simulated tests showed a 30% gain. [F056]

## Skills
- Vision: Depth Estimation [F001]
"""


def test_entry_must_open_with_flagship_fact(tmp_path):
    (tmp_path / "resume.tagged.md").write_text(TAGGED)
    bad = lead_bullets.check(tmp_path, {"resume_lead_facts": {"X001": "F080"}})
    assert any("X001 must open" in b for b in bad)
    assert any("leads with a caveat" in b for b in bad)


def test_clean_page_passes_and_absent_entry_is_ignored(tmp_path):
    good = TAGGED.replace("- Built a capture rig. [F047]\n", "").replace("Simulated tests showed", "Showed in simulation")
    (tmp_path / "resume.tagged.md").write_text(good)
    assert lead_bullets.check(tmp_path, {"resume_lead_facts": {"X001": "F080", "X009": "F001"}}) == []
