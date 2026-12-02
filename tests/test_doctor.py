import os
from datetime import date

import yaml

from agents import core, doctor


def _profile(env, **changes):
    path = core.DATA / "profile.yaml"
    p = yaml.safe_load(path.read_text())
    p.update(changes)
    path.write_text(yaml.safe_dump(p))
    return p


def test_example_profile_is_valid(env):
    assert [r[0] for r in doctor.profile_report()] == [doctor.OK]


def test_unknown_and_duplicate_fact_ids_fail(env):
    p = yaml.safe_load((core.DATA / "profile.yaml").read_text())
    p["facts"].append(dict(p["facts"][0]))
    p["skills"].append({"skill": "Rust", "level": "working", "evidence": ["F999"]})
    _profile(env, facts=p["facts"], skills=p["skills"])
    text = " ".join(r[2] for r in doctor.profile_report())
    assert "duplicate fact IDs" in text and "F999" in text


def test_publication_deadline_warns_then_fails(env):
    pub = {"id": "R001", "title": "T", "venue": "V", "status": "in_preparation",
           "planned_submission": "2026-12-04"}
    _profile(env, publications=[pub])
    soon = doctor.profile_report(today=date(2026, 12, 1))
    late = doctor.profile_report(today=date(2026, 12, 5))
    assert any(r[0] == doctor.WARN and r[1] == "deadlines" for r in soon)
    assert any(r[0] == doctor.FAIL and r[1] == "deadlines" for r in late)
    _profile(env, publications=[pub | {"status": "submitted"}])
    assert not any(r[1] == "deadlines" for r in doctor.profile_report(today=date(2026, 12, 5)))


def test_private_folder_permissions(env):
    os.chmod(core.PRIVATE, 0o755)
    try:
        assert any("others can read" in r[2] for r in doctor.private_folder())
    finally:
        os.chmod(core.PRIVATE, 0o700)


def test_missing_profile_and_crashing_check_reported(env, monkeypatch):
    (core.DATA / "profile.yaml").unlink()
    assert doctor.profile_report()[0][0] == doctor.FAIL
    monkeypatch.setattr(doctor, "CHECKS", (lambda: 1 / 0,))
    assert doctor.run()[0][0] == doctor.FAIL


def test_requirements_parsing(tmp_path):
    (tmp_path / "requirements.txt").write_text("pyyaml>=6.0\n# comment\nnot-a-real-pkg-xyz>=1\n")
    out = doctor.packages(tmp_path)
    assert any("not-a-real-pkg-xyz is not installed" in r[2] and r[0] == doctor.FAIL for r in out)
    assert not any("pyyaml" in r[2] for r in out)


def test_package_checks_respect_markers_and_version_specifiers(tmp_path, monkeypatch):
    (tmp_path / 'requirements.txt').write_text(
        'platform-pkg>=1; python_version < "3.12"\n'
        'platform-pkg>=4; python_version >= "3.12"\n'
        'test-pkg>=2,!=2.1\n'
    )
    monkeypatch.setattr(doctor.md, 'version', {'platform-pkg': '1.5', 'test-pkg': '2.1'}.__getitem__)
    from packaging.markers import Marker

    evaluate = Marker.evaluate
    def failures(python):
        monkeypatch.setattr(Marker, 'evaluate', lambda self: evaluate(self, {'python_version': python}))
        return [message for level, _, message in doctor.packages(tmp_path) if level == doctor.FAIL]

    assert failures('3.10') == ['test-pkg 2.1 does not satisfy !=2.1,>=2']
    assert 'platform-pkg 1.5 does not satisfy >=4' in failures('3.12')


def test_tracker_counts(env):
    core.connect().close()
    assert doctor.tracker()[0][0] == doctor.OK


def test_outdated_pre_push_hook_warns(tmp_path):
    import subprocess
    from agents import privacy
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    privacy.install_hook(tmp_path)
    assert all(level == doctor.OK for level, *_ in doctor.hooks(tmp_path))
    hook = tmp_path / ".git/hooks/pre-push"
    hook.write_text(hook.read_text().replace(' --remote "$1"', ""))
    assert any(level == doctor.WARN and "outdated" in msg for level, _, msg in doctor.hooks(tmp_path))


def test_doctor_reports_missing_ready_packet_without_creating_it(job):
    conn = core.connect()
    core.set_status(conn, job['id'], 'ready_for_review')
    d = core.job_dir(job['id'], conn, create=False)
    assert not d.exists()
    assert any(area == 'packets' and '1 lack' in message for _, area, message in doctor.tracker())
    assert not d.exists()
    assert core.get_job(conn, job['id'])['status'] == 'ready_for_review'
