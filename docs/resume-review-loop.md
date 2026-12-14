# Independent resume review loop

Use the advertised job and a fixed rubric, rather than adjusting the rubric to reach a requested score. Keep all candidate facts and output artifacts in ignored local directories.

1. Render the resume, extract its text, and run document checks.
2. Give each independent reviewer the same PDF, actual page preview, text, job description, and verified facts. Keep other reviewers' reports and scores hidden until the round is complete.
3. Use the panel rubric: ownership/engineering depth 30, visible impact/validation 30, role focus 20, communication 20. Review at the advertised experience level. A score is an AI editorial judgment, not an employer ATS result or hiring probability.
4. Preserve each raw review. Record the exact PDF hash with the round, scores, rubric components, and technical check results.
5. Merge supported edits, resolving conflicts without inventing evidence. Version the content and rendered artifact. Keep private application materials outside the public source tree.
6. Have reviewers inspect and rescore the new rendered artifact. They may keep or lower their scores. Do not reuse ratings from a different PDF or round up a sub-threshold rating.
7. Stop when each required reviewer meets the requested score and document checks pass. If the remaining barrier requires new evidence, retain the honest scores and identify that evidence rather than manufacture a passing rating.

The built-in panel makes one shared critique call and one editor call. `preferences.panel_min_score: 9.0` sets an advisory minimum across perspectives, not a release gate. The accuracy review and deterministic checks decide whether the packet is ready for human review. The built-in report identifies the reviewed draft by hash; visual inspection is separate.

Separately tasked coding agents can serve as independent reviewers during an interactive editing session. Identify those reviewers accurately and distinguish them from the built-in model personas and external human reviewers. Fractional ratings are supported. Retain the round history and publish a score table alongside the final PDF.

## Strict calibration and external examples

Enable `preferences.panel_strict_rubric: true` to require explained component scores whose exact sum agrees with the overall score. Correctness and parseability are gates rather than free points. Seven means qualified with material gaps; eight is competitive with material evidence or communication gaps; nine requires an exceptional main narrative, not simply eligibility or readiness. Preserve earlier reviews under their original rubric instead of comparing scores across changed scales as if they were equivalent.

Public examples to inspect, not copy: [Ruijie Fu’s perception resume](https://ruijiefu.com/pdfs/matic_most_recent_resume_RF.docx.pdf) makes component ownership, performance comparators and regression testing concrete; [Jason Liu’s robotics CV](https://jasonjzliu.com/data/main_page/Jason%20Liu%20Resume%202024-05-01.pdf) names owned software components and their validation. Their experience levels and document lengths differ; neither establishes a required employer brand, publication count or seniority for another candidate. These are self-published claims, not verified hiring outcomes.

[MIT CAPD](https://capd.mit.edu/resources/resumes/) emphasizes specific methods and accomplishments. [CMU’s graduate resume guide](https://www.cmu.edu/career/documents/sample-resumes-cover-letters/graduate_student_resume_guide_2026.pdf) supports concise, relevant, one-column graduate resumes. Borrow communication patterns only. Never import another person’s achievements or disclose confidential results to raise a rating.

## Designing a keyword-rich base resume

- Pick a role family and use one column, standard headings and visible link labels. Put relevant skills in a few labeled groups; put the strongest evidence in the top half. Prefer compact spacing and tighter copy to smaller type.
- Put the job's terminology in evidence-bearing bullets, not just the skills list. Name the system or method, what you owned, and the platform, benchmark or capability it enabled. For example: “Reduced pose-update runtime from 12 ms to 8 ms on a single CPU core by reusing feature buffers” is more convincing than “C++, optimization, localization.” The example is illustrative, not a claim to reuse.
- Prefer a scoped measurement with a baseline or a link to inspectable work. Keep simulation, hardware, component timing and end-to-end results distinct. Use only documented terms and leave out unsupported metrics, skills and pending publications.
- For a standalone sample, put `resume.pdf` and its `resume.json` in the same private folder and run `python checks/ats_parse.py <folder>` to check contact fields and section order without opening the tracker. Inspect the rendered page as well. For an actual application, map the base resume to the posting's real needs and build the normal packet; the sample is not an ATS ranking or a hiring prediction.

## Research-student comparisons

[Damien Koh's master's-student resume](https://dkoh555.github.io/Damien_Koh_Resume_042024.pdf) names a teleoperation package, the robots it enables and concrete software features. [Haochen Zhang's research history](https://haochenz11.github.io/resume/) identifies research problems and outputs within graduate roles. [Anurag Bagchi's CV](https://miccooper9.github.io/pdfs/Anurag_Bagchi_CV_precvpr.pdf) connects named methods to tasks and explicit comparisons; it includes more prior professional experience and is not an equivalent seniority benchmark. [Noam Buckman's graduate CV](https://people.csail.mit.edu/nbuckman/resume.pdf) groups research by the autonomy problems addressed. These are writing references, not endorsements or evidence of hiring success. Their page lengths, font sizes and achievement counts are not requirements.

Before editing individual bullets, check whether the page communicates the research problem, built system, candidate's contribution and strongest disclosable evidence. Avoid losing important constraints and deployment context while shortening text. Several disconnected chores can be less persuasive than one coherent two-line contribution. Review the full source inventory before saying that a writing weakness can only be fixed with new evidence.

The built-in panel is text-only: it does not attach page images. Its editor receives candidate-supplied fact text for supported revision planning, not as additional evidence for scoring the current PDF. It must report visual inspection as pending. An interactive reviewer can inspect rendered previews separately; record that distinction rather than attributing visual judgments to a text-only panel.
