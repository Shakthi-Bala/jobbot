# jobbot

**Find robotics and ML roles ranked by pay. Build evidence-cited application drafts with automated checks and advisory review. Never auto-apply.**

[![Tests](https://github.com/Shakthi-Bala/jobbot/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Shakthi-Bala/jobbot/actions/workflows/tests.yml)
[![Release](https://img.shields.io/github/v/release/Shakthi-Bala/jobbot)](https://github.com/Shakthi-Bala/jobbot/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

![Animated jobbot workflow: verified facts and a job description become tailored documents, checks, and a human review queue.](docs/assets/jobbot-workflow.gif)

*Replay of actual offline CLI output, including a reviewer-flagged bullet and its revision. Synthetic data and fixture review answers; no live model ratings.*

[Quick start](#quick-start) · [Example output](#example-output) · [Workflow](#workflow) · [Review panel](#review-panel) · [Configuration](docs/configuration.md)

jobbot is a Python toolkit for finding relevant roles, assessing fit, drafting tailored résumés and cover letters, and tracking applications. It combines structured AI tasks with document checks and an explicit review step. You review the materials and submit applications yourself.

## What it does

| Capability | What you get |
| --- | --- |
| Job discovery | Greenhouse, Lever, and Ashby boards, the SimplifyJobs new-grad and internship lists, manually supplied descriptions, and supported posting URLs. |
| Fit assessment | A no-AI pre-screen to rank the backlog, then strengths, gaps, quoted restrictions, and unresolved eligibility questions. |
| Application writing | A tailored résumé, a cover letter when requested or configured, and draft application answers. |
| Evidence checks | Fact references, metric consistency, required content, PDF extraction, page limits, and layout checks. |
| Review panel | One multi-perspective critique, one editor, and at most one advisory revision. |
| Application tracking | A SQLite tracker, Streamlit dashboard, spreadsheet export, optional Obsidian notes, outcome rates, interview prep, and follow-up reminders. |

Approved bullet wording can be reused across applications. A gap coach identifies missing requirements and suggests work that could supply the evidence.

## Quick start

Use Python 3.12 or newer for the audited dependency set. Python 3.10 is tested for compatibility but lacks some dependency security updates. Run these commands from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python jobbot.py demo
```

For exact, hash-checked versions (what CI tests and audits on Python 3.12), install `requirements.lock` instead: `python -m pip install --require-hashes -r requirements.lock`.

The offline demo runs the real import, packet, PDF-rendering, checks, and panel-report commands using the [example posting](data/evals/example-perception/posting.txt) and fictional profile. It supplies recorded JSON answers instead of calling a model. A fixture reviewer flags a vague contribution, the writer revises it using the same evidence, and the report records the pre-revision draft. No API key, browser login, job-board request, or application submission is needed.

Open the résumé, cover letter, `checks.json`, and `panel.md` in the packet directory printed at the end. Each run gets a fresh directory under `out/demo/`; `out/demo/latest.json` records the latest paths. Scores in this demo are fixtures, not assessments of an applicant. Your existing profile and tracker are untouched.

For your own applications, run `python jobbot.py init` and edit the local files below. Initialization creates the tracker and copies examples only where those files do not already exist.
Run `python jobbot.py doctor` any time for a read-only report on packages, PDF renderers, the private folder, profile references, publication deadlines, privacy hooks and the tracker; it exits non-zero when something will break a run.

### Your private folder

Everything personal lives outside the code checkout, in `~/jobbot-data` (set `JOBBOT_HOME` to use another place). It is created readable only by you, and Git cannot see it. In these docs, `data/...`, `out/...` and `models.yaml` mean files inside that folder; the checkout's own `data/` holds only public examples. Upgrading from an older layout: `python jobbot.py migrate-private` moves the files and never overwrites anything.

`python jobbot.py privacy --install-hook` installs local checks for your profile identifiers and known secret formats. Set a repository-local public alias and GitHub noreply email before committing. Keep unpublished papers in the private folder (for example `~/jobbot-data/research_paper/`).

Model settings come from the tracked [example configuration](models.example.yaml). `init` copies it to the private `models.yaml` for local changes; existing settings are preserved.

| File | Add |
| --- | --- |
| `data/profile.yaml` | Your verified experience, fact IDs, evidence, skills, work authorization, and preferences. |
| `data/answers_bank.yaml` | Your approved answers to common application questions. |
| `data/companies.yaml` | The companies and public ATS boards you want to monitor. |
| `models.yaml` | Manual or API mode and the model assigned to each role. |

See the [configuration guide](docs/configuration.md) for profile requirements and résumé settings.

### AI tasks

**Manual mode is the default.** It requires no API key. AI steps produce task files in `out/tasks/` for a coding-assistant session to answer. The CLI pauses until matching answer files are available; rerunning the command resumes the workflow.

```bash
python jobbot.py tasks          # list pending tasks
python jobbot.py tasks --check  # validate answer schemas
```

Open your coding assistant in this repository and type:

> Read AGENTS.md and answer the pending tasks in ~/jobbot-data/out/tasks. Validate the answers and rerun the paused command. Report any evidence gaps.

[AGENTS.md](AGENTS.md) documents the task/answer protocol and skill router; [CLAUDE.md](CLAUDE.md) points Claude Code to the same instructions. The assistant may need several rounds as later writing and review tasks are queued. Missing evidence requires your input.

**MCP tools.** `python jobbot.py mcp-config` prints the setup for Claude Desktop and the `claude mcp add` command for Claude Code. The assistant then gets jobbot tools: list jobs, read a job, read and answer pending tasks (answers are validated against each task's schema before they are saved), add a pasted posting, and run discovery, fit, packets, checks, outreach drafts and gaps. Marking applied, sent or an outcome, approving wording and the spreadsheet are not exposed. The server needs no extra packages.

**API mode** calls the Anthropic API. Set `mode: api` in `models.yaml` and provide `ANTHROPIC_API_KEY` in the process environment. Model identifiers must be available to your account. The built-in API adapter currently supports Anthropic models; other providers are not connected.

Task files and application packets contain candidate information. In either mode, the model service or coding assistant used to answer a task receives its contents.

### PDF rendering

Typst is the default renderer; its Python package is included in `requirements.txt`. For LaTeX output, set `preferences.resume_format: latex` and install a supported engine: Tectonic, latexmk, pdfLaTeX, or XeLaTeX, with the template's required packages and fonts.

Install Poppler's `pdftotext` and `pdfinfo` for PDF checks. On Debian or Ubuntu:

```bash
sudo apt install poppler-utils
```

LaTeX output uses an 11-point body with single line spacing. If a LaTeX engine is unavailable, the renderer writes a fallback note; the layout check flags that fallback rather than approving it as the intended LaTeX layout.

## Example output

This is a real rendered PDF from the offline demo. All names, projects, results, and review answers are fictional.

[![Rendered synthetic résumé](docs/assets/example-resume.png)](docs/assets/example-resume.pdf)

[Download the example PDF](docs/assets/example-resume.pdf) · [Panel report](docs/assets/example-panel.md) · [Check results](docs/assets/example-checks.json)

An excerpt from the generated check results:

```json
{
  "fact_ids": [],
  "numbers_match": [],
  "ats_parse": [],
  "length_limits": []
}
```

Empty lists mean those checks found no failures. They do not establish semantic truth or hiring success. The historical example report includes a `maybe` hiring-manager verdict and 7.2/10 fixture reader scores, illustrating how evidence gaps remain visible.

## Workflow

Commands are grouped under `job` (e.g. `job list --status ready_for_review`), `sync` (e.g. `sync discover`), and `ops` (e.g. `ops doctor`). Existing flat commands still work. Exit codes: 0 success, 1 operation failed or incomplete, 2 invalid CLI arguments (or a daily-run crash), 3 manual task pending.

### 1. Add a role

Save a job description as `jd.txt`, then import it with its actual application URL:

```bash
python jobbot.py add-jd jd.txt \
  --company "Example Robotics" \
  --title "Perception Engineer" \
  --url "https://careers.example.com/jobs/perception"
```

The command prints a job ID and the next step. In manual mode, complete any pending AI task and rerun the command to continue. For configured boards or supported posting URLs:

```bash
python jobbot.py discover --no-alerts
python jobbot.py ingest POSTING_URL
python jobbot.py jobs
python jobbot.py prescreen           # rank the unscored backlog by titles and keywords, no AI
python jobbot.py fit --top 10        # spend model calls on the ten best matches only
python jobbot.py dedupe --dry-run    # the same role from several sources; --likely after checking
python jobbot.py simplify --dry-run  # SimplifyJobs new-grad/internship matches (opt-in in companies.yaml)
python jobbot.py boards --top 10     # Greenhouse/Lever/Ashby boards seen on Simplify, not yet in companies.yaml
```

Simplify jobs close automatically when their listing closes or the posting disappears. jobbot never scrapes Workday or company sites: they are queued in `out/simplify/needs_description.md`, and a connected assistant can read each posting in its own browser and add it through MCP (see the [configuration guide](docs/configuration.md)).
### 2. Build and review

Replace `JOB_ID` with the printed identifier:

```bash
python jobbot.py version JOB_ID       # résumé version picked for this job; add perception|rl|robotics_swe|ml to override
python jobbot.py packet JOB_ID
python jobbot.py checks JOB_ID
```

Every scored job gets a résumé version from the posting's keywords (title weighted highest); `master --for JOB_ID` renders that one-pager, and your override survives re-scoring.

The pipeline drafts documents, runs checks, requests reviews, and revises within fixed limits. Missing answers or unresolved findings appear under `needs_input`, not `ready_for_review`. The dashboard and daily report show how many questions still need answers. Update your profile or answer bank, then rebuild the packet.

`--force` can override a fit-based skip, but not a manual skip, a blocked posting, or disclosed pay below your salary floor. Use `python jobbot.py unskip JOB_ID` to undo a manual skip. Pay-only refreshes apply the floor; unlisted pay is not treated as below the floor.

Each application has its own directory under `out/`. Depending on the posting and configuration, it contains:

```text
out/<application>/
├── resume.pdf             # rendered résumé
├── cover_letter.pdf       # when requested or configured
├── answers.md             # application answers and input requests
├── wording.md             # approved wording versus new drafts
├── changes.diff           # wording changes
├── checks.json            # document check results
├── review.md              # accuracy review findings
├── panel.md               # reader scores and editor feedback
└── ats.json               # lexical coverage diagnostic
```

Open the PDFs and read the reports before submitting. Fact and number checks catch specific errors; a citation alone does not prove that a paraphrase is accurate.

### 3. Record what you submit

```bash
python jobbot.py approve JOB_ID       # retain approved bullet wording
python jobbot.py mark-applied JOB_ID --list-resumes  # preview archived versions and hashes
python jobbot.py mark-applied JOB_ID --resume-version 1  # after submitting, choose the actual version
python jobbot.py followups --draft
python jobbot.py outcome JOB_ID interview --note "Recruiter screen scheduled"
python jobbot.py prep JOB_ID          # interview prep from the posting and the résumé you sent
```

Use `--resume-file /path/to/submitted.pdf` for an exact PDF from outside the archive, or `--no-resume` to record an application without linking a PDF. Use `--date YYYY-MM-DD` to backdate it. `mark-applied` records one application and follow-up per job. The CLI promotes wording only when the chosen version has an archived tagged source. Earlier archives without tagged sources can still be linked.

The dashboard asks which archive version you sent. In the spreadsheet, a row with a résumé needs `Yes` in **Applied?** and a version (e.g. `v1`) or `none` in **Submitted résumé**. To archive a different PDF, use the CLI.

`prep` writes `interview_prep.md` in the job folder: likely questions tied to posting lines, STAR stories built only from cited facts, honest answers for gaps, topics to refresh and questions to ask. Outreach and follow-up commands prepare drafts; you send the messages yourself.

## Review panel

One model call critiques the draft from several perspectives; a second call turns that feedback into an editing plan. These are not independent reviewers. The panel can suggest one revision, and its report identifies the draft it assessed. Neither a low score nor a simulated rejection blocks a packet. The deterministic checks and accuracy review still run on any revised draft.

The advisory target uses the **lowest** perspective score on a 1–10 scale (`panel_min_score`, default 8). Manual accuracy review is labeled `self`: the same assistant can write, edit, and review. Always review the rendered PDF before applying.

**Scores are AI editorial assessments.** They are not employer ATS results or interview probabilities. The built-in panel reads extracted PDF text; visual inspection of the rendered page remains a separate step. See the [review workflow and scoring rubric](docs/resume-review-loop.md).

## Dashboard and daily use

```bash
streamlit run dashboard/app.py
python jobbot.py sheet               # refresh the application spreadsheet
python jobbot.py gaps --top 10       # assess gaps in the highest-paying roles
python jobbot.py weekly              # funnel plus reply/interview rates by source, pay band, résumé version
python jobbot.py obsidian            # one Obsidian note per job + a dashboard (set up in data/connectors.yaml)
python run_daily.py --top 3          # discovery, fit, and up to three packets
python jobbot.py schedule --install  # run discovery + fit daily at 08:00 (systemd user timer)
```

The scheduled run defaults to `--no-packets --fit-top 20`: it never builds packets on its own and spends model calls on the 20 best pre-screened jobs. Change it with `--args` and `--time`; preview the unit files with `python jobbot.py schedule`, and remove them with `--remove`. A timer does not see your shell's variables: in API mode put `ANTHROPIC_API_KEY=...` in the private `.env` (mode 600), which the unit loads; `--install` refuses otherwise. Both `fit` and the daily runner report scored, pending, stale, failed, and skipped counts. Failed or stale fit work returns exit 1; a manual-task pause without errors returns 3. Updated systemd units treat exit 3 as an expected pause; rerun `schedule --install` with your preferred options to refresh an existing unit.

Obsidian notes keep your own text and tags. Ticking a note's `i_applied` box only reminds you to run `mark-applied`, which records the exact résumé you sent.

Manual-mode runs can pause for task answers. API-mode runs can incur model costs, particularly with the full review panel. Token usage is recorded in the decision log.

Tracker timestamps, calendar dates, and follow-up calculations use UTC consistently.

## Privacy and boundaries

The private profile, answers bank, credentials, tracker, uploaded résumé directory, and generated application folders are ignored by Git. Review staged files before committing; `.gitignore` does not remove files that were already tracked.

```bash
python jobbot.py privacy
python jobbot.py privacy --install-hook
python jobbot.py backup --verify     # encrypted (gpg/age) backup of the private folder
```

`backup` streams the private folder from tar straight into gpg (passphrase, or `--recipient` key) or age, so no plaintext archive is written; SQLite is snapshotted in memory (or Linux tmpfs on Python 3.10; an interrupted process can leave a RAM-backed copy there). The result is mode 600 in `~/backup/jobbot`, or alongside a custom `JOBBOT_HOME` (`--to`, `JOBBOT_BACKUP_DIR`). Use `--keep N` to prune older jobbot archives after a successful write. Keep a copy off-device and store its decryption key or passphrase separately. `doctor` warns about unencrypted archives or data copies in that folder, stale backups, and private-looking jobbot files left in `~/Downloads`, `~/Desktop` or `~/Documents`.

The privacy command checks tracked files against identifiers in the active local profile, configured secrets, common credential formats, and private filenames. The push hook also inspects Git author and committer metadata, commit messages, and changed paths. CI scans introduced commit objects for common credential formats and private paths, without access to your private profile. Its pre-push hook checks the committed contents of every outgoing commit, including earlier versions hidden by a clean working copy. PDF text and metadata are inspected; unreadable documents, oversized files, and unknown binaries require review. Synthetic image assets have reviewed hashes in [the public asset manifest](docs/assets/public-assets.json).

This is a targeted check, not a universal secret detector or an audit of copies already hosted elsewhere. Git attribution is public, including on old commits. Changing your local identity does not remove existing history; a history rewrite is a separate, coordinated operation and cannot recall forks or clones. Revoke any exposed credentials first. The configured repository URL is permitted for project links and badges. Keep credentials in the process environment or the ignored `.env` file.

The application workflow prepares materials for human review. It does not submit applications or send recruiter outreach. External model calls, job-board requests, and explicitly configured notifications still communicate with their respective services.

## Development

```bash
python -m pytest
python jobbot.py eval run baseline
python jobbot.py eval compare baseline candidate
```

Tests use isolated fixtures and do not require paid model calls. CI also checks commit privacy, Ruff, mypy, coverage, lock reproducibility, and dependency advisories. After editing dependency inputs, regenerate the lock with `sh scripts/lock_requirements.sh` under Python 3.12 and pip-tools 7.5.3. [GitHub Actions](.github/workflows/tests.yml) runs them on Python 3.10 and 3.12 with Typst and PDF tools installed. Saved evaluations help compare prompt changes; inspect their inputs before running model-backed evaluations. The [changelog](CHANGELOG.md) records fixes and remaining limitations.

| Directory | Purpose |
| --- | --- |
| [`agents/`](agents/) | Discovery, fit, writing, review, rendering, and tracking. |
| [`checks/`](checks/) | Deterministic checks against packet content and artifacts. |
| [`skills/`](skills/) | Agent instructions, reader personas, and playbooks. |
| [`templates/`](templates/) | LaTeX and Typst document templates. |
| [`principles/`](principles/) | Evidence, eligibility, and human-review rules. |
| [`tests/`](tests/) | Regression tests and isolated fixtures. |

The workflow structure draws inspiration from [pstack](https://github.com/cursor/plugins/tree/main/pstack): focused skills, fixed playbooks, and rules enforced in code.

Licensed under the [MIT License](LICENSE).
