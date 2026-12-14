"""The saved V9 style governs rendered output, not job-specific wording."""
import json
import re

import pytest
import yaml

from agents import core, latex, master, tailor
from checks import ats_parse, fact_ids, required_content
from checks._lib import pdf_pages, pdf_text
from tests.test_checks import good_packet


@pytest.fixture
def v9_content(job):
    profile = core.load_profile()
    profile['preferences'].update(resume_style='v9', resume_format='typst', resume_pages=2,
                                  resume_summary=False, resume_body_font_size=11,
                                  resume_publications_in_projects=True, resume_show_awards=True,
                                  resume_skill_groups={'Tools': ['PyTorch', 'ROS 2', 'Python']})
    profile['awards'] = [{'text': 'Example Scholarship', 'facts': ['E001']}]
    profile['publications'] = [
        {'id': 'R001', 'title': 'Example Paper', 'authors': 'A. Test, B. Test', 'self_name': 'B. Test',
         'status': 'submitted', 'venue': 'Example Conference', 'project_ref': 'P001'},
        {'id': 'R002', 'title': 'Private Research Title', 'status': 'submitted', 'venue': 'Private Venue',
         'project_ref': 'P002', 'disclosure': 'private'},
    ]
    (core.DATA / 'profile.yaml').write_text(yaml.safe_dump(profile))
    profile = core.load_profile()
    content = tailor.enforce(good_packet(), profile, job['id'], ['ROS 2'])
    profile['experience'][0]['resume_title'] = 'Graduate Researcher'
    facts = core.facts_by_id(profile)
    content['projects'] = [
        {'ref_id': p['id'], 'bullets': [{'text': facts[f]['text'], 'fact_ids': [f]} for f in p['facts']]}
        for p in profile['projects']
    ]
    return profile, content


def test_v9_locked_across_postings_and_citation_visibility(job, v9_content):
    if not latex.engine():
        pytest.skip('no LaTeX engine')
    profile, content = v9_content
    for i, keyword in enumerate(('ROS 2', 'Python')):
        posting = dict(job, raw_text=keyword, title='Research Scientist')
        content['summary']['text'] = f'Robotics M.S. student working with {keyword}.'
        assert tailor.decide_pages(posting, {}, profile)[0] == 1
        d = tailor.write_packet(posting, content, profile, i + 1, pages=2)
        tailor.render(d)
        data = json.loads((d / 'resume.json').read_text())
        info = json.loads((d / 'meta.json').read_text())
        text = pdf_text(d / 'resume.pdf')
        assert keyword in data['summary'] and data['skills'][0]['items'][0] == keyword
        assert info['resume_style'] == 'v9' and info['pages'] == pdf_pages(d / 'resume.pdf') == 1
        assert data['sections'] == ['summary', 'education', 'experience', 'projects', 'publications', 'skills']
        assert data['section_headings']['projects'] == 'Projects'
        assert data['section_headings']['experience'] == 'Experience'
        assert 'Example Scholarship' not in text and 'Private Research Title' not in text and 'Private Venue' not in text
        tex = (d / 'resume.tex').read_text()
        assert r'\fontsize{9.0}{10.8}\selectfont' in tex and 'left=1.016 cm, right=1.016 cm' in tex
        assert r'\textbf{B. Test}' in tex
        assert not ats_parse.check(d) and not fact_ids.check(d)
        assert not required_content.resume_requirements(d, profile['preferences'], info)


def test_v9_rejects_wrong_counts_and_does_not_fall_back(job, v9_content, monkeypatch):
    profile, content = v9_content
    content['projects'][0]['bullets'].append({'text': 'Another point', 'fact_ids': ['F001']})
    content['projects'].pop()
    content['summary'] = None
    d = tailor.write_packet(job, content, profile, 1)
    info = json.loads((d / 'meta.json').read_text())
    problems = '\n'.join(required_content.resume_requirements(d, profile['preferences'], info))
    assert all(message in problems for message in ('cited summary', 'exactly 4 distinct projects', 'exactly 2 distinct bullets'))
    monkeypatch.setattr(latex, 'compile_pdf', lambda _: None)
    with pytest.raises(core.JobbotError, match='V9 resume style requires a LaTeX engine'):
        tailor.render(d)
    assert (d / 'resume.tex').exists() and not (d / 'resume.pdf').exists()


def test_v9_master_uses_style_and_withholds_incomplete_pdf(v9_content, monkeypatch):
    if not latex.engine():
        pytest.skip('no LaTeX engine')
    _, content = v9_content
    source = {'families': {'perception': {
        'label': 'Perception', 'experience': ['X001'], 'projects': ['P001'], 'skill_categories': [],
    }}, 'summaries': {'perception': content['summary']}, 'entries': {
        e['ref_id']: [dict(b, families=['perception']) for b in e['bullets']]
        for e in content['experience'] + content['projects']}}
    monkeypatch.setattr(master, 'load', lambda: source)
    result = master.render(posting_text='Python')
    pdf = result['dir'] / 'resume.pdf'
    resume = json.loads((result['dir'] / 'resume.json').read_text())
    assert resume['skills'][0]['items'][0] == 'Python'
    assert pdf_pages(pdf) == 1 and not any(result['results'].values())
    assert re.search(r'\nProjects\n', pdf_text(pdf))
    source['entries'].pop('P004')
    result = master.render()
    assert any('exactly 4' in p for p in result['results']['required_content']) and not pdf.exists()
