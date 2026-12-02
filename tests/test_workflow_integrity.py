"""Cross-command regressions for application records and pipeline decisions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
from threading import Barrier

import pytest

import jobbot
import run_daily
from agents import bank, core, discover, fit, packet, prep, simplify, tailor, tracker
from agents.schemas import FitResult
from tests.test_checks import good_packet


def _shortlist(conn, jid):
    conn.execute("INSERT INTO fit (job_id, score, decision) VALUES (?, 95, 'shortlist')", (jid,))
    core.set_status(conn, jid, 'shortlisted')


def test_cli_records_selected_older_pdf_and_only_its_wording(job, monkeypatch, capsys):
    jid = job['id']
    with closing(core.connect()) as conn:
        folder = core.job_dir(jid, conn)
        pdf, tagged = folder / 'resume.pdf', folder / 'resume.tagged.md'
        for text in ('Built a ROS 2 perception pipeline', 'Implemented a ROS 2 perception pipeline'):
            pdf.write_bytes(f'%PDF-1.7\n{text}'.encode())
            tagged.write_text(f'### Example [X001]\n- {text} [F003]\n')
            core.record_document(conn, jid, 'resume', pdf, tagged=tagged)
        latest, submitted = tracker.resume_versions(conn, jid)
        jobbot.main(['mark-applied', jid, '--list-resumes'])
        listed = capsys.readouterr().out
        assert all(doc['sha256'] in listed for doc in (latest, submitted))
        assert conn.execute('SELECT COUNT(*) FROM actions').fetchone()[0] == 0
        with pytest.raises(SystemExit) as error:
            jobbot.main(['mark-applied', jid])
        assert error.value.code == 1
        jobbot.main(['job', 'applied', jid, '--resume-version', '1'])
        assert submitted['sha256'] in capsys.readouterr().out
        assert conn.execute("SELECT doc_id FROM actions WHERE action='applied'").fetchone()[0] == submitted['id']
        assert [item['text'] for item in bank.load()['X001']] == ['Built a ROS 2 perception pipeline']
        from checks import _lib
        monkeypatch.setattr(_lib, 'pdf_text', lambda p: p.read_text().splitlines()[-1])
        assert prep.sent_resume(conn, jid) == 'Built a ROS 2 perception pipeline'
        core.private_path(submitted['path']).unlink()
        assert prep.sent_resume(conn, jid) == ''  # never substitutes the mutable draft
        with pytest.raises(core.JobbotError, match='already recorded with a different'):
            tracker.mark_applied(jid, resume_version=2)


def test_cli_archives_external_pdf_without_promoting_draft(job, tmp_path):
    jid = job['id']
    submitted = tmp_path / 'submitted.PDF'
    submitted.write_bytes(b'%PDF-1.4\nExact submitted bytes')
    draft = core.job_dir(jid) / 'resume.tagged.md'
    draft.write_text('### Example [X001]\n- New draft [F003]\n')
    digest = core.sha256_file(submitted)
    jobbot.main(['mark-applied', jid, '--resume-file', str(submitted), '--date', '2025-01-01'])
    submitted.unlink()
    with closing(core.connect()) as conn:
        doc = conn.execute('SELECT d.* FROM actions a JOIN documents d ON d.id=a.doc_id').fetchone()
        assert doc['sha256'] == core.sha256_file(core.private_path(doc['path'])) == digest
        assert doc['tagged_path'] is None and not bank.path().exists()
        assert conn.execute('SELECT due FROM followups').fetchone()[0] == '2025-01-11'


def test_concurrent_application_is_saved_once_and_sqlite_rejects_another(job):
    jid = job['id']
    with closing(core.connect()) as conn:
        path = core.job_dir(jid, conn) / 'resume.pdf'
        path.write_bytes(b'%PDF-1.4\nSynthetic resume')
        doc_id = core.record_document(conn, jid, 'resume', path)
        barrier = Barrier(2, timeout=10)

        def record(_):
            barrier.wait()
            return tracker.mark_applied(jid, resume_version=1)

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(record, range(2))) == [doc_id, doc_id]
        assert conn.execute("SELECT COUNT(*) FROM actions WHERE action='applied'").fetchone()[0] == 1
        assert conn.execute('SELECT COUNT(*) FROM followups').fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError, match='already recorded'):
            core.record_action(conn, jid, 'me', 'applied')


def test_tracker_upgrade_preserves_legacy_application_rows(job):
    jid = job['id']
    with closing(core.connect()) as conn, conn:
        conn.execute('DROP TRIGGER one_application_insert')
        conn.execute('ALTER TABLE documents DROP COLUMN tagged_path')
        conn.executemany("INSERT INTO actions (job_id, action, detail) VALUES (?, 'applied', ?)",
                         [(jid, 'first'), (jid, 'duplicate')])
    with closing(core.connect()) as conn:
        assert [r[0] for r in conn.execute('SELECT detail FROM actions ORDER BY id')] == ['first', 'duplicate']
        assert 'tagged_path' in {r['name'] for r in conn.execute('PRAGMA table_info(documents)')}
        with pytest.raises(sqlite3.IntegrityError, match='already recorded'):
            core.record_action(conn, jid, 'me', 'applied')


def _good_fit(*args, **kwargs):
    return FitResult(score=95, strengths=[], gaps=[], restrictions=[], unknowns=[], questions=[], summary='Fixture')


def test_dashboard_skip_survives_cli_rescore_and_force_until_unskipped(job, monkeypatch, capsys):
    jid = job['id']
    with closing(core.connect()) as conn:
        _shortlist(conn, jid)
        calls = []
        monkeypatch.setattr(core, 'llm_json', lambda *a, **k: calls.append(1) or _good_fit())
        tracker.edit_draft(jid)
        jobbot.main(['job', 'fit', jid])
        assert 'manually skipped' in capsys.readouterr().out
        assert packet.build(jid, offline=True, force=True)['status'] == 'skipped'
        assert not calls and core.get_job(conn, jid)['status'] == 'skipped'
        assert not core.job_dir(jid, create=False).exists()
        jobbot.main(['job', 'unskip', jid])
        jobbot.main(['job', 'fit', jid])
        assert calls == [1] and core.get_job(conn, jid)['status'] == 'shortlisted'
        assert not core.manually_skipped(conn, jid)
        core.set_draft_status(conn, jid, 'packet_drafted')


def test_skip_wins_during_score_even_if_pipeline_status_did_not_change(job, monkeypatch):
    jid = job['id']
    with closing(core.connect()) as conn:
        core.set_status(conn, jid, 'skipped')  # originally a model skip

        def score(*args, **kwargs):
            tracker.edit_draft(jid)  # now a human skip, same status
            return _good_fit()

        monkeypatch.setattr(core, 'llm_json', score)
        result = fit.run([jid])
        assert result.stale == 1 and result.scored == 0 and result.exit_code == 1
        assert core.get_job(conn, jid)['status'] == 'skipped'
        assert tracker.fit_row(conn, jid) is None


def test_packet_missing_answers_visible_and_can_return_to_ready(job, monkeypatch, capsys):
    jid = job['id']
    with closing(core.connect()) as conn:
        _shortlist(conn, jid)
        monkeypatch.setattr(tailor, 'draft', lambda *a: good_packet())
        monkeypatch.setattr(tailor, 'unslop', lambda paragraphs, profile: paragraphs)
        jobbot.main(['packet', jid, '--offline', '--skip-review'])
        assert '1 unanswered application question' in capsys.readouterr().out
        assert core.get_job(conn, jid)['status'] == 'needs_input'
        ready, needs = tracker.packet_queues(conn)
        assert not ready and needs[0]['unanswered'] == 1
        assert '1 unanswered application question' in tracker.daily_log([], [])
        core.set_status(conn, jid, 'ready_for_review')  # old packets get the warning too
        assert not tracker.packet_queues(conn)[0]
        parsed = json.loads(job['parsed_json'])
        parsed['application_questions'].remove('Describe your FPGA experience')
        conn.execute('UPDATE jobs SET parsed_json=? WHERE id=?', (core.dumps(parsed), jid))
        conn.commit()
        result = packet.build(jid, offline=True, skip_review=True)
        assert result['status'] == 'ready_for_review' and result['unanswered'] == 0
        assert not tracker.packet_queues(conn)[1]


def test_cached_ready_packet_restores_archive_without_redrafting(job, monkeypatch):
    jid = job['id']
    with closing(core.connect()) as conn:
        _shortlist(conn, jid)
        parsed = json.loads(job['parsed_json'])
        parsed['application_questions'] = []
        conn.execute('UPDATE jobs SET parsed_json=? WHERE id=?', (core.dumps(parsed), jid))
        conn.commit()
        monkeypatch.setattr(tailor, 'draft', lambda *a: good_packet())
        monkeypatch.setattr(tailor, 'unslop', lambda paragraphs, profile: paragraphs)
        first = packet.build(jid, offline=True, skip_review=True)
        assert first['status'] == 'ready_for_review'
        doc, = tracker.resume_versions(conn, jid)
        archive = core.private_path(doc['path'])
        archive.unlink()
        monkeypatch.setattr(tailor, 'draft', lambda *a: pytest.fail('packet should use its checkpoint'))
        assert packet.build(jid, offline=True, skip_review=True) == first
        assert core.sha256_file(archive) == doc['sha256']
        assert [row['id'] for row in tracker.resume_versions(conn, jid)] == [doc['id']]
        assert tracker.packet_queues(conn)[0][0]['id'] == jid


@pytest.mark.parametrize('missing', ['draft', 'archive'])
def test_missing_packet_files_are_not_reported_as_ready(job, missing):
    jid = job['id']
    with closing(core.connect()) as conn:
        core.set_status(conn, jid, 'ready_for_review')
        folder = core.job_dir(jid, conn)
        (folder / 'meta.json').write_text(json.dumps({'job_id': jid}))
        for name in ('resume.pdf', 'answers.md'):
            (folder / name).write_text('fixture')
        core.record_document(conn, jid, 'resume', folder / 'resume.pdf')
        assert tracker.packet_queues(conn)[0][0]['id'] == jid
        if missing == 'draft':
            (folder / 'answers.md').unlink()
        else:
            core.private_path(tracker.resume_versions(conn, jid)[0]['path']).unlink()
        ready, needs = tracker.packet_queues(conn)
        assert not ready and needs[0]['id'] == jid
        assert 'restore or rebuild' in needs[0]['issue']
        assert 'Packets ready for your review\n\n- none' in tracker.daily_log([], [])
        assert core.get_job(conn, jid)['status'] == 'ready_for_review'


@pytest.mark.parametrize('ceiling', [0, 60000])
def test_pay_only_ats_refresh_blocks_packets_and_recovers_when_pay_unlisted(env, monkeypatch, ceiling):
    post = discover._greenhouse_job('example', {'id': 42, 'title': 'Engineer', 'content': 'Build robots.'})
    with closing(core.connect()) as conn:
        [jid] = discover.upsert_jobs(conn, [post | discover._pay(100000, 120000, '', 'ats')], {}, parse=False)
        _shortlist(conn, jid)
        low = post | discover._pay(None, ceiling, '', 'ats')
        monkeypatch.setattr(discover, 'fetch_by_url', lambda url: low)
        assert packet.build(jid, force=True)['status'] == 'below_salary_floor'
        assert core.get_job(conn, jid)['comp_max'] == ceiling
        assert not core.job_dir(jid, create=False).exists()
        monkeypatch.setattr(run_daily.discover, 'run', lambda **kwargs: [])
        monkeypatch.setattr(run_daily.packet, 'build', lambda jid: pytest.fail('excluded job was drafted'))
        run_daily.main([])
        discover.upsert_jobs(conn, [post], {}, parse=False, min_pay=80000)
        row = core.get_job(conn, jid)
        assert row['status'] == 'discovered' and row['comp_max'] is None
        assert tracker.fit_row(conn, jid) is None


def test_simplify_recheck_refreshes_pay_but_preserves_application_history(env, monkeypatch):
    post = discover._greenhouse_job('example', {'id': 42, 'title': 'Engineer', 'content': 'Build robots.'})
    post.update(source='simplify', comp_max=150000)
    with closing(core.connect()) as conn:
        [jid] = discover.upsert_jobs(conn, [post], {}, parse=False)
        _shortlist(conn, jid)
        tracker.mark_applied(jid, no_resume=True)
        tracker.record_outcome(jid, 'interview')
        conn.execute("UPDATE jobs SET last_verified='2000-01-01' WHERE id=?", (jid,))
        conn.commit()
        monkeypatch.setattr(discover, 'fetch_by_url', lambda url: post | {'comp_max': 40000})
        assert simplify.verify_postings(conn, min_pay=80000) == []
        row = core.get_job(conn, jid)
        assert (row['status'], row['comp_max']) == ('interview', 40000)
        assert tracker.fit_row(conn, jid)['score'] == 95


@pytest.mark.parametrize('case,code', [('pending', 3), ('stale', 1), ('failed', 1), ('scored', 0)])
def test_fit_and_daily_report_the_same_exit_code(job, monkeypatch, capsys, case, code):
    jid = job['id']

    def score(*args, **kwargs):
        if case == 'pending':
            raise core.ManualTaskPending('example', core.OUT / 'example.task.md')
        if case == 'failed':
            raise core.JobbotError('simulated provider error')
        return dict(job_id=jid, score=95, pay='pay not listed', blockers=[],
                    decision='stale' if case == 'stale' else 'shortlist')

    monkeypatch.setattr(fit, 'score_job', score)
    monkeypatch.setattr(discover, 'run', lambda **kwargs: [])
    monkeypatch.setattr(tracker, 'daily_log', lambda *args: 'done')
    for invoke in (lambda: jobbot.main(['fit', jid]), lambda: run_daily.main(['--no-packets'])):
        if code:
            with pytest.raises(SystemExit) as result:
                invoke()
            assert result.value.code == code
        else:
            invoke()
        assert f'1 {case}' in capsys.readouterr().out


def test_dashboard_skip_survives_future_refresh_at_below_floor_pay(job):
    jid = job['id']
    with closing(core.connect()) as conn:
        tracker.edit_draft(jid)
        discover.upsert_jobs(conn, [dict(job) | {'comp_max': 60000}], {}, parse=False, min_pay=80000)
        assert core.get_job(conn, jid)['status'] == 'skipped'
        assert core.manually_skipped(conn, jid)
        tracker.unskip(jid)
        discover.upsert_jobs(conn, [dict(job) | {'comp_max': 60000}], {}, parse=False, min_pay=80000)
        assert core.get_job(conn, jid)['status'] == 'below_salary_floor'


def test_pay_only_board_poll_demotes_existing_shortlist(env, monkeypatch):
    post = discover._greenhouse_job('example', {'id': 23, 'title': 'Engineer', 'content': 'Build robots.'})
    with closing(core.connect()) as conn:
        [jid] = discover.upsert_jobs(conn, [post | {'comp_max': 120000}], {}, parse=False)
        _shortlist(conn, jid)
        monkeypatch.setattr(core, 'load_companies', lambda: [{'ats': 'greenhouse', 'slug': 'example'}])
        monkeypatch.setattr(discover, 'fetch_board', lambda *a: [post | {'comp_max': 60000}])
        assert discover.poll_boards(conn, {}, min_pay=80000) == []
        row = core.get_job(conn, jid)
        assert (row['active'], row['status'], row['comp_max']) == (1, 'below_salary_floor', 60000)


def test_fit_does_not_spend_call_on_known_below_floor_backlog(job, monkeypatch):
    from agents import prescreen
    jid = job['id']
    with closing(core.connect()) as conn:
        conn.execute('UPDATE jobs SET comp_max=0 WHERE id=?', (jid,))
        conn.commit()
        monkeypatch.setattr(core, 'llm_json', lambda *a, **k: pytest.fail('below-floor job reached model'))
        assert prescreen.rank(conn) == []
        assert not fit.run(top=1).results
        assert fit.run([jid]).skipped == 1
        profile = core.load_profile()
        profile['targets']['min_base_salary_usd'] = 0
        assert prescreen.rank(conn, profile)[0]['job_id'] == jid


def test_sheet_requires_submitted_version_instead_of_guessing(job):
    from agents import sheet
    jid = job['id']
    with closing(core.connect()) as conn:
        pdf = core.job_dir(jid, conn) / 'resume.pdf'
        pdf.write_bytes(b'%PDF-1.4\nSynthetic resume')
        doc = core.record_document(conn, jid, 'resume', pdf)
        edits = {jid: {'applied': 'Yes'}}
        errors = {}
        assert sheet.apply_edits(conn, edits, errors) == []
        assert '--resume-version' in errors[jid]
        edits[jid]['resume_version'] = 'v1'
        assert sheet.apply_edits(conn, edits) == [jid]
        assert conn.execute("SELECT doc_id FROM actions WHERE action='applied'").fetchone()[0] == doc
