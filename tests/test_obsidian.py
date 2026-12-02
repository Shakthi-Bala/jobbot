"""Obsidian notes: one per job, user text preserved, never inside a git repository by accident."""
import subprocess

import pytest

from agents import core, obsidian


@pytest.fixture
def vault(env, job):
    v = env / "vault"
    (v / ".obsidian").mkdir(parents=True)
    conn = core.connect()
    conn.execute("UPDATE jobs SET status='shortlisted', comp_min=150000, comp_max=200000 WHERE id=?", (job["id"],))
    conn.execute("INSERT INTO fit (job_id, score, strengths_json, gaps_json, restrictions_json, unknowns_json, "
                 "questions_json, decision) VALUES (?, 81, ?, ?, ?, ?, ?, 'shortlist')",
                 (job["id"], core.dumps([{"text": "PRIVATE-RESULT 3.8%", "fact_ids": ["F001"]}]),
                  core.dumps(["No CUDA"]), core.dumps([{"type": "export_control", "quote": "U.S. persons"}]),
                  core.dumps(["Sponsorship not stated"]), core.dumps([])))
    conn.commit()
    return v


def test_notes_and_dashboard(vault, job):
    cfg = {"vault": str(vault), "folder": "Jobs"}
    assert obsidian.sync(dry_run=True, cfg=cfg)["written"] == 1 and not (vault / "Jobs").exists()
    r = obsidian.sync(cfg=cfg)
    assert (r["notes"], r["created"]) == (1, 1)
    note = next((vault / "Jobs").glob("Example Robotics - Perception Engineer*.md"))
    text = note.read_text()
    assert f"jobbot_id: {job['id']}" in text and "$150,000–$200,000" in text and "No CUDA" in text
    assert "> U.S. persons" in text and "## My notes" in text
    assert "PRIVATE-RESULT" not in text                                    # strengths are opt-in
    assert f"[[{note.stem}]]" in (vault / "Jobs" / obsidian.DASHBOARD).read_text()
    assert obsidian.sync(cfg=cfg)["written"] == 0                          # idempotent


def test_user_text_survives_and_notes_can_move(vault, job):
    cfg = {"vault": str(vault), "folder": "Jobs"}
    obsidian.sync(cfg=cfg)
    note = next((vault / "Jobs").glob("Example*.md"))
    moved = vault / "Jobs" / "Archive" / "my name.md"
    moved.parent.mkdir()
    text = note.read_text().replace("tags:\n- job", "tags:\n- job\n- dream").replace(
        "## My notes\n", "## My notes\nRecruiter said hi.\n") + "\nfooter of mine\n"
    moved.write_text(text.replace("---\n", "---\nmine: kept\n", 1))
    note.unlink()
    core.connect().execute("UPDATE jobs SET status='needs_input' WHERE id=?", (job["id"],)).connection.commit()
    obsidian.sync(cfg=cfg)
    assert not note.exists()
    new = moved.read_text()
    assert "status: needs_input" in new and "Recruiter said hi." in new and "footer of mine" in new
    assert "mine: kept" in new and "- dream" in new
    assert obsidian.sync(cfg=cfg | {"include_strengths": True})["written"] == 1
    assert "PRIVATE-RESULT" in moved.read_text()


def test_refuses_unsafe_vaults(vault, env):
    with pytest.raises(core.JobbotError, match="not an Obsidian vault"):
        obsidian.sync(cfg={"vault": str(env)})
    with pytest.raises(core.JobbotError, match="inside the vault"):
        obsidian.sync(cfg={"vault": str(vault), "folder": "../out"})
    subprocess.run(["git", "init", "-q"], cwd=vault, check=True)
    with pytest.raises(core.JobbotError, match="git repository"):
        obsidian.sync(cfg={"vault": str(vault)})
    assert obsidian.sync(cfg={"vault": str(vault), "allow_git": True})["notes"] == 1
    (vault / "Jobs" / obsidian.DASHBOARD).write_text("my own note")
    with pytest.raises(core.JobbotError, match="not written by jobbot"):
        obsidian.sync(cfg={"vault": str(vault), "allow_git": True})


def test_config_lives_in_private_connectors_file(env):
    with pytest.raises(core.JobbotError, match="connectors.yaml"):
        obsidian.config()
    (core.DATA / "connectors.yaml").write_text("obsidian:\n  vault: ~/v\n")
    assert obsidian.config_present() and obsidian.config()["vault"] == "~/v"


def test_ticking_applied_only_reminds(vault, job):
    cfg = {"vault": str(vault), "folder": "Jobs"}
    obsidian.sync(cfg=cfg)
    note = next((vault / "Jobs").glob("Example*.md"))
    assert "i_applied: false" in note.read_text()
    assert obsidian.sync(cfg=cfg)["reminders"] == []
    note.write_text(note.read_text().replace("i_applied: false", "i_applied: true"))
    r = obsidian.sync(cfg=cfg)
    assert [m["job_id"] for m in r["reminders"]] == [job["id"]]
    assert core.get_job(core.connect(), job["id"])["status"] != "applied"       # nothing recorded
    assert "i_applied: true" in note.read_text()                                 # your tick is kept
    assert f"mark-applied {job['id']}" in (vault / "Jobs" / obsidian.DASHBOARD).read_text()
    core.connect().execute("UPDATE jobs SET status='applied' WHERE id=?", (job["id"],)).connection.commit()
    assert obsidian.sync(cfg=cfg)["reminders"] == []                             # recorded: no reminder


def test_ticked_task_outside_generated_block():
    block = f"{obsidian.START}\n- [x] Applied\n{obsidian.END}"
    assert not obsidian.ticked_applied(f"---\njobbot_id: x\n---\n{block}\n## My notes\n- [ ] Applied\n")
    assert obsidian.ticked_applied(f"---\njobbot_id: x\n---\n{block}\n## My notes\n- [x] Applied 12/2\n")
    assert obsidian.ticked_applied("- [X] I applied")
    assert not obsidian.ticked_applied("---\n: : bad yaml [\n---\nnothing")


def test_unparseable_frontmatter_is_never_rewritten(vault, job):
    cfg = {"vault": str(vault), "folder": "Jobs"}
    obsidian.sync(cfg=cfg)
    note = next((vault / "Jobs").glob("Example*.md"))
    broken = note.read_text().replace("tags:", "my_notes: Interview: Tuesday\ntags:", 1)
    note.write_text(broken)
    core.connect().execute("UPDATE jobs SET status='needs_input' WHERE id=?", (job["id"],)).connection.commit()
    assert obsidian.sync(cfg=cfg)["written"] == 0 and note.read_text() == broken


def test_sync_preserves_frontmatter_comments_and_updates_existing_closed_notes(vault, job):
    cfg = {"vault": str(vault)}
    result = obsidian.sync(cfg=cfg)
    note = next(result['folder'].glob('Example*.md'))
    note.write_text(note.read_text().replace('status: shortlisted', '# My status note\nstatus: shortlisted # inline'))
    with core.connect() as conn:
        conn.execute("UPDATE jobs SET status='closed', active=0 WHERE id=?", (job['id'],))
    assert obsidian.sync(cfg=cfg)['written'] == 1
    assert '# My status note\nstatus: closed # inline' in note.read_text()


def test_sync_does_not_overwrite_intervening_edits(vault, job, monkeypatch):
    cfg = {"vault": str(vault)}
    result = obsidian.sync(cfg=cfg)
    note = next(result['folder'].glob('Example*.md'))
    real = obsidian._replace_note
    def edit_then_replace(path, text, snapshot):
        if path == note:
            path.write_text(path.read_text() + '\nMy concurrent edit.\n')
        real(path, text, snapshot)
    monkeypatch.setattr(obsidian, '_replace_note', edit_then_replace)
    with core.connect() as conn:
        conn.execute("UPDATE jobs SET status='closed' WHERE id=?", (job['id'],))
    result = obsidian.sync(cfg=cfg)
    assert result['conflicts'] == [note.name] and result['written'] == 0
    assert 'My concurrent edit.' in note.read_text()
