import pytest
import json

from agents import core
from checks import numbers_match


@pytest.mark.parametrize('claim', ['Wrote one regression case per category', 'Processed one at a time',
    'Implemented a one-stage detector', 'Two projects show how I work'])
def test_honest_nonmeasurement_wording_passes(env, tmp_path, claim):
    (tmp_path / 'resume.tagged.md').write_text(f'- {claim} [F004]')
    assert numbers_match.check(tmp_path) == []


@pytest.mark.parametrize('tool', ['Python 3', 'OpenCV 4', 'CUDA 12'])
def test_verified_tool_version_is_not_a_measurement(env, tmp_path, monkeypatch, tool):
    profile = core.load_profile()
    profile['facts'].append({'id': 'F099', 'text': 'Ported Python 3, OpenCV 4 and CUDA 12.'})
    monkeypatch.setattr(core, 'load_profile', lambda: profile)
    (tmp_path / 'resume.tagged.md').write_text(f'- Ported to {tool} [F099]')
    assert numbers_match.check(tmp_path) == []


@pytest.mark.parametrize('claim', ['Finishing my M.S. in May 2027', 'Graduating in 2027', 'Expected 2027'])
def test_cited_education_dates_are_supported_in_prose(env, tmp_path, claim):
    (tmp_path / 'cover_letter.tagged.md').write_text(f'- {claim} [E001]')
    assert numbers_match.check(tmp_path) == []


@pytest.mark.parametrize('claim', ['Led one engineer', 'Processed two scenes', 'Served dozens of labs',
    'Reduced latency by half', 'Improved by an order of magnitude',
    'A one-stage detector ran at 99 FPS', 'Expected 2027 FPS', 'Graduating in June 2027',
    'Graduating in May 2027 after processing 2027 scenes', 'Python 3 delivered 90 percent accuracy',
    'Five projects show how I work'])
def test_context_rules_do_not_allow_invented_measurements(env, tmp_path, claim):
    (tmp_path / 'resume.tagged.md').write_text(f'- {claim} [E001][F004]')
    assert numbers_match.check(tmp_path)


@pytest.mark.parametrize('claim', ['Reduced latency by 72', 'Reached 72 mAP', 'Reached 72% mAP',
                                    'Reached 72% accuracy', 'Reached 72 FPS mIoU'])
def test_matching_number_does_not_authorize_a_different_metric(env, tmp_path, claim):
    (tmp_path / 'cover_letter.tagged.md').write_text(f'{claim} [F002]\n')
    assert numbers_match.check(tmp_path)


def test_multiplier_shaped_employer_name_does_not_exempt_measurements(env, tmp_path):
    (tmp_path / 'meta.json').write_text(json.dumps({'company': '1X'}))
    letter = tmp_path / 'cover_letter.tagged.md'
    letter.write_text('- For the robotics role at 1X, I build simulation tools. [F004]\n')
    assert numbers_match.check(tmp_path) == []
    letter.write_text('- For the robotics role at 1X, I improved throughput by 1X. [F004]\n')
    assert numbers_match.check(tmp_path)
