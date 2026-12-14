"""Reviewer feedback encoded for every resume: advisors in headings, excluded entries,
result-framing guidance in both drafting paths, and no pending results on the page."""
import json

import pytest
import yaml

from agents import bank, core, latex, master, privacy, tailor
from agents.schemas import MasterResume
from checks import pending_results, run_all
from tests.test_checks import good_packet


def edit_profile(change) -> dict:
    path = core.DATA / "profile.yaml"
    profile = yaml.safe_load(path.read_text())
    change(profile)
    path.write_text(yaml.safe_dump(profile, sort_keys=False, allow_unicode=True))
    return core.load_profile()


def entry(profile: dict, ref: str) -> dict:
    return next(e for e in profile["experience"] + profile["projects"] if e["id"] == ref)


def set_advisor(profile):
    entry(profile, "X001")["advisor"] = "Prof. Ada J. Lee"


def exclude_p001(profile):
    entry(profile, "P001")["resume_exclude"] = True


# ------------------------------------------------------------- drafting prompts

def test_tailored_draft_gets_framing_rules_and_never_sees_excluded_entries(job, monkeypatch):
    edit_profile(exclude_p001)
    approved = {"P001": [{"text": "Implemented an Open3D filter", "fact_ids": ["F001"]}],
                "X001": [{"text": "Built a ROS 2 perception pipeline", "fact_ids": ["F003"]}]}
    monkeypatch.setattr(bank, "load", lambda profile: approved)
    monkeypatch.setattr(master, "load", lambda: None)
    seen = {}

    def model(role, system, user, schema, **kwargs):
        seen.update(system=system, user=user)
        return good_packet()

    monkeypatch.setattr(core, "llm_json", model)
    tailor.draft(core.connect(), job["id"])

    assert tailor.RESULT_FRAMING_GUIDANCE in seen["user"]
    assert tailor.XYZ_GUIDANCE in seen["user"]
    assert "Pending results stay off the page" in seen["user"]
    assert "keep it in the bullet" in seen["user"]
    assert "candidate's own contribution" in seen["user"]
    assert "Skill names must be unambiguous" in seen["user"]
    assert "Team results name the candidate's part" in seen["system"]
    assert "No pending results on the page" in seen["system"]
    assert "Synthetic warehouse point-cloud filtering" not in seen["user"]
    assert "Implemented an Open3D filter" not in seen["user"]
    assert "Built a ROS 2 perception pipeline" in seen["user"]


def test_master_draft_gets_framing_rules_and_skips_excluded_entries(env, monkeypatch):
    edit_profile(exclude_p001)
    seen = {}

    def model(role, system, user, schema, **kwargs):
        seen.update(system=system, user=user)
        return MasterResume(entries=[], summaries=[], families=[])

    monkeypatch.setattr(core, "llm_json", model)
    master.draft()
    assert tailor.RESULT_FRAMING_GUIDANCE in seen["user"]
    assert "result-framing rules" in seen["system"]
    assert "Synthetic warehouse point-cloud filtering" not in seen["user"]


def test_master_content_skips_excluded_entries(env):
    profile = edit_profile(exclude_p001)
    bank_data = {"families": {}, "summaries": {}, "entries": {
        "P001": [{"text": "Implemented an Open3D filter", "fact_ids": ["F001"], "priority": 1}],
        "P002": [{"text": "Trained a segmentation baseline", "fact_ids": ["F002"], "priority": 1}]}}
    content = master.content_for(bank_data, profile, None)
    assert [p["ref_id"] for p in content["projects"]] == ["P002"]


# ------------------------------------------------------------- enforcement

def test_enforce_and_writer_drop_excluded_entries(job):
    profile = edit_profile(exclude_p001)
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    assert "P001" not in [p["ref_id"] for p in content["projects"]]
    assert "P002" in [p["ref_id"] for p in content["projects"]]
    # A master or hand-built packet that still names the entry is filtered on write.
    content["projects"].append({"ref_id": "P001", "bullets": [
        {"text": "Implemented an Open3D point-cloud filter", "fact_ids": ["F001"]}]})
    d = tailor.write_packet(job, content, profile, version=1)
    resume = json.loads((d / "resume.json").read_text())
    assert "P001" not in [p["ref_id"] for p in resume["projects"]]
    assert "### Synthetic warehouse point-cloud filtering" not in (d / "resume.tagged.md").read_text()


# ------------------------------------------------------------- advisors

def test_advisor_reaches_heading_and_resume_json(job):
    profile = edit_profile(set_advisor)
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    d = tailor.write_packet(job, content, profile, version=1)
    x = json.loads((d / "resume.json").read_text())["experience"][0]
    assert x["advisor"] == "Prof. Ada J. Lee"
    assert "Graduate Research Assistant, advised by Prof. Ada J. Lee, Example Perception Lab" in (
        d / "resume.tagged.md").read_text()


def test_no_advisor_means_no_attribution_and_verifier_is_never_used(job):
    profile = core.load_profile()
    assert entry(profile, "X001").get("verifier")
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    d = tailor.write_packet(job, content, profile, version=1)
    assert json.loads((d / "resume.json").read_text())["experience"][0]["advisor"] == ""
    assert "advised by" not in (d / "resume.tagged.md").read_text()
    assert "Advisor name" not in (d / "resume.json").read_text()


def test_latex_prints_advisor_after_title_with_a_tie(tmp_path):
    resume = {"person": {"name": "A", "email": "", "phone": "", "location": "", "links": {}},
              "layout": {"presentation": "research"}, "summary": "", "courses": [],
              "education": [], "skills": [], "projects": [],
              "experience": [
                  {"title": "Student Researcher", "org": "U, Lab", "employer": "U", "team": "Lab",
                   "advisor": "Prof. Ada J. Lee", "dates": "Jan 2026 – Present", "bullets": ["Built x"]},
                  {"title": "Intern", "org": "Co", "employer": "Co", "team": "", "advisor": "",
                   "dates": "2025", "bullets": ["Did y"]}]}
    tex = latex.render_tex(resume, tmp_path / "r.tex").read_text()
    assert r"\textbf{Lab} | \textit{Student Researcher}, advised by Prof.~Ada J. Lee" in tex
    assert tex.count("advised by") == 1


def test_typst_template_reads_the_advisor():
    template = (core.TEMPLATES / "resume.typ").read_text()
    assert 'x.at("advisor", default: "")' in template and "advised by" in template


def test_advisor_names_are_private_identifiers():
    ids = privacy.identifiers({"experience": [{"advisor": "Prof. Ada J. Lee"}]})
    assert ids["prof. ada j. lee"] == "advisor"


# ------------------------------------------------------------- pending results

def resume_with(tmp_path, *bullets):
    (tmp_path / "resume.json").write_text(json.dumps({
        "summary": "", "experience": [{"heading": "Researcher, Lab", "bullets": list(bullets)}],
        "projects": []}))
    return tmp_path


@pytest.mark.parametrize("bullet", [
    "Model inference: 18 Hz on an embedded board; testing range estimates up to 10 m away.",
    "Achieved [X m] mean depth error on obstacles at 18 Hz.",
    "Reached TBD success across trials.",
    "Built a grasp benchmark; evaluation is ongoing.",
    "Depth accuracy is currently being evaluated on hardware.",
    "Range accuracy to be measured in flight.",
])
def test_pending_results_flags_unfinished_claims(tmp_path, bullet):
    problems = pending_results.check(resume_with(tmp_path, bullet))
    assert len(problems) == 1


@pytest.mark.parametrize("bullet", [
    "Built a Qt testing dashboard for a warehouse sorter; added a CAN interface.",
    "Tested the planner on three warehouse layouts.",
    "Ran unit testing and integration testing in CI with GoogleTest.",
    "Reached 52% mIoU versus 47% for a copy-last baseline on 800 validation scenes.",
    "I want to work on models that are tested on real vehicles, not only on benchmarks.",
    "Each release is evaluated against the frozen benchmark.",
])
def test_pending_results_allows_completed_work(tmp_path, bullet):
    assert pending_results.check(resume_with(tmp_path, bullet)) == []


def test_pending_results_reads_tagged_batch_resumes(tmp_path):
    (tmp_path / "resume.tagged.md").write_text(
        "## Experience\n### Researcher, Lab, Jan 2026 – Present [X001]\n"
        "- Deployed at 18 Hz; testing range estimates up to 10 m. [F001]\n"
        "- Built a sensor rig [F002]\n")
    problems = pending_results.check(tmp_path)
    assert len(problems) == 1 and "Researcher, Lab" in problems[0]


def test_pending_results_runs_with_every_packet():
    assert run_all.PACKET["pending_results"] is pending_results.check


def test_typst_pdf_prints_the_advisor(job):
    import subprocess
    profile = edit_profile(set_advisor)
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    d = tailor.write_packet(job, content, profile, version=1)
    tailor.render(d)
    text = subprocess.run(["pdftotext", "-layout", str(d / "resume.pdf"), "-"],
                          capture_output=True, text=True, check=True).stdout
    assert "Graduate Research Assistant, advised by Prof. Ada J. Lee" in text


def test_unpublished_papers_are_private_paths():
    assert privacy.inspect_blob(b"%PDF-1.7", "research_paper/draft.pdf", {}, {}, []) == [
        "research_paper/draft.pdf: private file must not be tracked"]


# ------------------------------------------------------------- publications

def add_publication(status="in_preparation", **extra):
    def change(profile):
        profile["publications"] = [dict({"id": "R001", "title": "Example Optics for Depth",
                                         "authors": "A. Lee et al.", "venue": "Example Conf 2027",
                                         "status": status, "kind": "extended abstract"}, **extra)]
    return change


@pytest.mark.parametrize('format_', ['typst', 'latex'])
def test_supported_award_is_cited_and_rendered(job, format_):
    from checks import ats_parse, fact_ids
    from checks._lib import pdf_text

    if format_ == 'latex' and not latex.engine():
        pytest.skip('no LaTeX engine')
    profile = core.load_profile()
    profile['preferences']['resume_format'] = format_
    profile['education'][0]['honors'] = ['Example Scholarship']
    profile['awards'] = [
        {'text': 'Example Project Showcase — Audience Choice', 'facts': ['F003']},
        {'text': 'Example Scholarship', 'facts': [profile['education'][0]['id']]},
        {'text': 'Not for release', 'disclosure': 'private'},
    ]
    content = tailor.enforce(good_packet(), profile, job['id'], ['ROS 2'])
    d = tailor.write_packet(job, content, profile, version=1)
    assert 'Example Project Showcase — Audience Choice [F003]' in (d / 'resume.tagged.md').read_text()
    tailor.render(d)
    assert not fact_ids.check(d)
    assert not ats_parse.check(d)
    parsed = pdf_text(d / 'resume.pdf')
    assert 'Audience Choice' in parsed and 'Not for release' not in parsed
    assert parsed.count('Example Scholarship') == 1


@pytest.mark.parametrize('fact', ['F999', 'F003'])
def test_awards_reject_unknown_or_private_citations(fact):
    profile = {'facts': [{'id': 'F003', 'disclosure': 'private'}],
               'awards': [{'text': 'Example award', 'facts': [fact]}]}
    with pytest.raises(core.JobbotError, match='non-private fact IDs'):
        tailor.awards(profile)


def test_candidate_approved_resume_title_preserves_source_role(job):
    profile = core.load_profile()
    original = entry(profile, 'X001')['title']
    entry(profile, 'X001')['resume_title'] = 'Graduate Perception Researcher'
    content = tailor.enforce(good_packet(), profile, job['id'], ['ROS 2'])
    d = tailor.write_packet(job, content, profile, version=1)
    assert entry(profile, 'X001')['title'] == original
    assert '### Graduate Perception Researcher,' in (d / 'resume.tagged.md').read_text()
    assert json.loads((d / 'resume.json').read_text())['experience'][0]['title'] == 'Graduate Perception Researcher'


def test_publication_status_wording_comes_from_code():
    pubs = tailor.publications({"publications": [
        {"id": "R001", "title": "A", "venue": "V 2027", "status": "in_preparation"},
        {"id": "R002", "title": "B", "venue": "V 2027", "status": "under_review", "authors": "A. Lee, B. Kim"},
        {"id": "R003", "title": "C", "venue": "V 2027", "status": "accepted", "resume_exclude": True},
        {"id": "R004", "title": "", "venue": "V 2027", "status": "submitted"}]})
    assert [tailor.publication_line(p) for p in pubs] == [
        "A. In preparation for V 2027.", "A. Lee, B. Kim. B. Under review at V 2027."]
    etal = tailor.publications({"publications": [
        {"id": "R005", "title": "D", "venue": "V 2027", "status": "submitted", "authors": "A. Lee et al."}]})
    assert tailor.publication_line(etal[0]) == "A. Lee et al. D. Submitted to V 2027."
    starred = tailor.publications({"publications": [
        {"id": "R006", "title": "E", "venue": "V 2027", "status": "in_preparation",
         "authors": "A. Lee*, B. Kim*, C. Park", "note": "*Equal contribution."}]})
    assert tailor.publication_line(starred[0]) == (
        "A. Lee*, B. Kim*, C. Park. E. In preparation for V 2027. *Equal contribution.")


def test_unknown_publication_status_is_refused():
    with pytest.raises(core.JobbotError):
        tailor.publications({"publications": [{"id": "R001", "title": "A", "venue": "V",
                                               "status": "basically_accepted"}]})


def test_publications_reach_tagged_resume_json_and_typst_pdf(job):
    import subprocess
    profile = edit_profile(add_publication())
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    d = tailor.write_packet(job, content, profile, version=1)
    resume = json.loads((d / "resume.json").read_text())
    assert resume["publications"][0]["status"] == "In preparation for Example Conf 2027 (extended abstract)"
    assert resume['sections'].index('publications') == resume['sections'].index('education') + 1
    assert "### A. Lee et al. Example Optics for Depth. In preparation for Example Conf 2027 (extended abstract). [R001]" in (
        d / "resume.tagged.md").read_text()
    tailor.render(d)
    text = subprocess.run(["pdftotext", "-layout", str(d / "resume.pdf"), "-"],
                          capture_output=True, text=True, check=True).stdout
    assert "PUBLICATIONS" in text and "In preparation for Example Conf 2027" in text
    assert "A. Lee et al. Example Optics for Depth." in text and "al.." not in text
    edit_profile(add_publication(authors="A. Lee*, B. Kim*", note="*Equal contribution."))
    d = tailor.write_packet(job, content, core.load_profile(), version=2)
    tailor.render(d)
    text = subprocess.run(["pdftotext", "-layout", str(d / "resume.pdf"), "-"],
                          capture_output=True, text=True, check=True).stdout
    flat = " ".join(text.split())
    assert "A. Lee*, B. Kim*. Example Optics for Depth." in flat and "*Equal contribution." in flat


@pytest.mark.parametrize('format_', ['typst', 'latex'])
def test_publications_appear_between_education_and_awards(job, format_):
    from checks import ats_parse
    from checks._lib import pdf_text

    if format_ == 'latex' and not latex.engine():
        pytest.skip('no LaTeX engine')
    profile = edit_profile(add_publication(status='submitted', authors='A. Lee, B. Kim', self_name='B. Kim'))
    profile['preferences']['resume_format'] = format_
    profile['awards'] = [{'text': 'Audience Choice', 'facts': ['F003']}]
    d = tailor.write_packet(job, tailor.enforce(good_packet(), profile, job['id'], ['ROS 2']), profile, version=1)
    tailor.render(d)
    parsed = pdf_text(d / 'resume.pdf')
    order = json.loads((d / 'resume.json').read_text())['sections']
    start = order.index('education')
    assert order[start:start + 3] == ['education', 'publications', 'awards']
    assert parsed.index('EDUCATION') < parsed.index('PUBLICATIONS') < parsed.index('AWARDS')
    assert not ats_parse.check(d)


@pytest.mark.parametrize('format_', ['typst', 'latex'])
def test_project_citation_and_hidden_awards(job, format_):
    from checks import ats_parse, fact_ids
    from checks._lib import pdf_text

    if format_ == 'latex' and not latex.engine():
        pytest.skip('no LaTeX engine')
    profile = edit_profile(add_publication(status='submitted', authors='A. Lee, B. Kim', self_name='B. Kim'))
    profile['preferences'].update(resume_format=format_, resume_publications_in_projects=True,
                                  resume_show_awards=False)
    education = profile['education'][0]
    education['honors'] = ['Example Scholarship']
    profile['awards'] = [{'text': 'Example Scholarship', 'facts': [education['id']]}]
    content = tailor.enforce(good_packet(), profile, job['id'], ['ROS 2'])
    d = tailor.write_packet(job, content, profile, version=1)
    tagged = (d / 'resume.tagged.md').read_text()
    assert '#### A. Lee, B. Kim. Example Optics for Depth.' in tagged.split('## Projects\n')[1]
    tailor.render(d)
    text = pdf_text(d / 'resume.pdf')
    assert text.index('PROJECTS') < text.index('Publication:')
    assert 'B. Kim.' in text
    assert 'PUBLICATIONS' not in text and 'AWARDS' not in text and 'Example Scholarship' not in text
    assert not ats_parse.check(d) and not fact_ids.check(d)


@pytest.mark.parametrize('format_', ['typst', 'latex'])
def test_publication_status_next_to_linked_project(job, format_):
    from checks import ats_parse
    from checks._lib import pdf_text

    if format_ == 'latex' and not latex.engine():
        pytest.skip('no LaTeX engine')
    profile = edit_profile(add_publication(status='submitted', project_ref='P001'))
    profile['preferences']['resume_format'] = format_
    content = tailor.enforce(good_packet(), profile, job['id'], ['ROS 2'])
    d = tailor.write_packet(job, content, profile, version=1)
    tailor.render(d)
    assert 'PUBLICATIONS' in pdf_text(d / 'resume.pdf')
    text = pdf_text(d / 'resume.pdf')
    assert 'Submitted to Example Conf 2027' in text.split('PROJECTS', 1)[1].split('PUBLICATIONS', 1)[0]
    assert not ats_parse.check(d)
    profile['publications'][0]['disclosure'] = 'private'
    tailor.write_packet(job, content, profile, version=2)
    tailor.render(d)
    assert 'Example Conf 2027' not in pdf_text(d / 'resume.pdf')


@pytest.mark.parametrize('format_', ['typst', 'latex'])
def test_publications_between_projects_and_technical_skills(job, format_):
    from checks import ats_parse
    from checks._lib import pdf_text

    if format_ == 'latex' and not latex.engine():
        pytest.skip('no LaTeX engine')
    profile = edit_profile(add_publication(status='submitted', project_ref='P001'))
    profile['preferences'].update(resume_format=format_, resume_publications_after_projects=True,
                                  resume_presentation='research', resume_show_awards=False)
    d = tailor.write_packet(job, tailor.enforce(good_packet(), profile, job['id'], ['ROS 2']), profile, version=1)
    tailor.render(d)
    parsed = pdf_text(d / 'resume.pdf').upper()
    positions = [parsed.index(f'\n{heading}\n') for heading in
                 ('EDUCATION', 'PROJECTS', 'PUBLICATIONS', 'TECHNICAL SKILLS')]
    assert positions == sorted(positions)
    assert 'SELECTED PROJECTS' not in parsed and not ats_parse.check(d)
    tagged = (d / 'resume.tagged.md').read_text()
    assert tagged.index('## Projects\n') < tagged.index('## Publications\n') < tagged.index('## Skills\n')


def test_latex_prints_publications_section(tmp_path):
    resume = {"person": {"name": "A", "email": "", "phone": "", "location": "", "links": {}},
              "layout": {"presentation": "research"}, "summary": "", "courses": [],
              "education": [], "skills": [], "projects": [], "experience": [],
              "publications": [{"byline": "A. Lee*, B. Kim.", "title": "Example Optics for Depth",
                                "status": "In preparation for Example Conf 2027",
                                "note": "*Equal contribution."}]}
    tex = latex.render_tex(resume, tmp_path / "r.tex").read_text()
    assert r"\section{Publications}" in tex
    assert (r"A. Lee*, B. Kim. \textit{Example Optics for Depth}. In preparation for Example Conf 2027."
            r" *Equal contribution.") in tex


def test_passed_planned_submission_needs_a_status_update(job, monkeypatch):
    from checks import required_content
    profile = edit_profile(add_publication(planned_submission="2020-01-01"))
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    d = tailor.write_packet(job, content, profile, version=1)
    assert any("planned_submission date has passed" in p for p in required_content.check(d))
    edit_profile(add_publication(planned_submission="2999-01-01"))
    assert not any("planned_submission" in p for p in required_content.check(d))


@pytest.mark.parametrize('visibility', [{'resume_exclude': True}, {'disclosure': 'private'}])
def test_hidden_publication_stays_out_of_writer_input_and_packet(job, visibility):
    from agents import doctor
    from checks import required_content

    profile = edit_profile(add_publication(planned_submission='2020-01-01', **visibility))
    assert not tailor.resume_profile(profile)['publications']
    assert not tailor.publications(profile)
    content = tailor.enforce(good_packet(), profile, job['id'], ['ROS 2'])
    d = tailor.write_packet(job, content, profile, version=1)
    assert 'Example Optics for Depth' not in (d / 'resume.tagged.md').read_text()
    assert not any('planned_submission' in issue for issue in required_content.check(d))
    assert not any(topic == 'deadlines' for _, topic, _ in doctor.profile_report())


def test_publication_titles_are_private_identifiers():
    ids = privacy.identifiers({"publications": [{"title": "Example Optics for Depth"}]})
    assert "example optics for depth" in ids


def test_full_yaml_dates_in_the_profile_serialize(job, monkeypatch):
    import datetime
    edit_profile(add_publication(planned_submission="2026-12-04"))
    path = core.DATA / "profile.yaml"
    path.write_text(path.read_text().replace("planned_submission: '2026-12-04'",
                                             "planned_submission: 2026-12-04"))
    assert isinstance(core.load_profile()["publications"][0]["planned_submission"], datetime.date)
    monkeypatch.setattr(master, "load", lambda: None)
    monkeypatch.setattr(core, "llm_json", lambda *a, **k: good_packet())
    tailor.draft(core.connect(), job["id"])  # must not raise on the date object
    assert core.dumps({"d": datetime.date(2026, 12, 4)}) == '{\n  "d": "2026-12-04"\n}'


def test_self_name_is_bold_in_latex_and_typst(job, tmp_path):
    import subprocess
    pubs = tailor.publications({"publications": [
        {"id": "R001", "title": "Example Optics", "venue": "V 2027", "status": "in_preparation",
         "authors": "A. Lee*, B. Kim*, C. Park", "self_name": "B. Kim", "note": "*Equal contribution."}]})
    assert pubs[0]["byline_parts"] == ["A. Lee*, ", "B. Kim", "*, C. Park."]
    resume = {"person": {"name": "A", "email": "", "phone": "", "location": "", "links": {}},
              "layout": {"presentation": "research"}, "summary": "", "courses": [],
              "education": [], "skills": [], "projects": [], "experience": [], "publications": pubs}
    tex = latex.render_tex(resume, tmp_path / "r.tex").read_text()
    assert r"A. Lee*, \textbf{B. Kim}*, C. Park. \textit{Example Optics}." in tex
    profile = edit_profile(add_publication(authors="A. Lee*, B. Kim*", self_name="B. Kim"))
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    d = tailor.write_packet(job, content, profile, version=1)
    tailor.render(d)
    assert "A. Lee*, B. Kim*. Example Optics for Depth." in " ".join(subprocess.run(
        ["pdftotext", str(d / "resume.pdf"), "-"], capture_output=True, text=True, check=True).stdout.split())


def test_self_name_must_appear_in_authors():
    with pytest.raises(core.JobbotError):
        tailor.publications({"publications": [{"id": "R001", "title": "A", "venue": "V",
                                               "status": "submitted", "authors": "A. Lee",
                                               "self_name": "A. Leee"}]})


# ------------------------------------------------------------- education honors

def test_education_honors_reach_tagged_json_latex_and_typst(job, tmp_path):
    import subprocess
    def change(profile):
        profile["education"][0]["honors"] = ["Example Merit Scholarship"]
    profile = edit_profile(change)
    content = tailor.enforce(good_packet(), profile, job["id"], ["ROS 2"])
    d = tailor.write_packet(job, content, profile, version=1)
    resume = json.loads((d / "resume.json").read_text())
    assert resume["education"][0]["honors"] == ["Example Merit Scholarship"]
    assert "- Example Merit Scholarship [E001]" in (d / "resume.tagged.md").read_text()
    tailor.render(d)
    text = subprocess.run(["pdftotext", str(d / "resume.pdf"), "-"], capture_output=True,
                          text=True, check=True).stdout
    assert "Example Merit Scholarship" in text
    for layout in ({"presentation": "research", "compact_education": True},
                   {"presentation": "research"}, {"presentation": "classic"}):
        data = dict(resume, layout=layout)
        tex = latex.render_tex(data, tmp_path / "r.tex").read_text()
        assert "Example Merit Scholarship" in tex


def test_requested_compact_layout_reaches_latex(job, tmp_path):
    def change(profile):
        profile['preferences'].update(resume_body_font_size=10.5, resume_margin_in=0.55,
            resume_compact_spacing=True, resume_compact_education=True,
            resume_honors_inline=True, resume_skills_natural_wrap=True)
        profile['education'][0]['honors'] = ['Example Scholarship']
    profile = edit_profile(change)
    content = tailor.enforce(good_packet(), profile, job['id'], ['ROS 2'])
    d = tailor.write_packet(job, content, profile, version=1)
    resume = json.loads((d / 'resume.json').read_text())
    ctx = latex.context(resume)
    assert ctx['body_font_size'] == 10.5
    assert ctx['margin_cm'] == pytest.approx(1.397)
    assert ctx['entry_gap_pt'] == 1
    assert '~' not in str(ctx['skills'][0]['names_tex'])
    tex = latex.render_tex(resume, tmp_path / 'compact.tex').read_text()
    assert r'\fontsize{10.5}{12.6}\selectfont' in tex
    assert r'\titlespacing{\section}{0pt}{5pt}{2pt}' in tex
    assert 'itemsep=0.5pt' in tex
    assert 'Example Scholarship' in tex.split(r'\hfill')[0]


def test_nine_point_heros_layout(tmp_path):
    resume = {'person': {'name': 'Example'}, 'layout': {
        'font_family': 'sans', 'body_font_size': 9, 'margin_in': 0.4,
        'presentation': 'research', 'compact_spacing': True,
    }}
    tex = latex.render_tex(resume, tmp_path / 'compact.tex').read_text()
    assert r'\fontsize{9.0}{10.8}\selectfont' in tex
    assert 'left=1.016 cm, right=1.016 cm' in tex
    assert r'\setmainfont{texgyreheros}' in tex
    assert r'\titlespacing{\section}{0pt}{3pt}{1pt}' in tex


def test_base_skills_kept_and_exact_posting_matches_lead_their_group(job):
    profile = core.load_profile()
    profile['facts'].append({'id': 'F099', 'disclosure': 'private'})
    profile['skills'].append({'skill': 'Private Tool', 'level': 'working', 'evidence': ['F099']})
    profile['preferences'].update(resume_include_base_skills=True, resume_skill_groups={
        'Tools': ['PyTorch', 'ROS 2', 'Private Tool', 'Not Verified'],
        'Duplicate': ['ROS 2'],
    })
    job = dict(job, raw_text='ROS2 experience is required; ROS 2 preferred.')
    content = tailor.enforce(good_packet(), profile, job['id'], [])
    content['skills'] = []  # inventory, not model selection, governs opted-in output
    d = tailor.write_packet(job, content, profile, version=1)
    assert json.loads((d / 'resume.json').read_text())['skills'] == [
        {'category': 'Tools', 'items': ['ROS 2', 'PyTorch']},
    ]
    assert 'Tools: ROS 2, PyTorch' in (d / 'resume.tagged.md').read_text()


@pytest.mark.parametrize('layout', [{'body_font_size': 8}, {'margin_in': 0.3}])
def test_unsafe_layout_sizes_are_rejected(layout):
    with pytest.raises(core.JobbotError):
        latex.context({'person': {}, 'layout': layout})
