# Changelog

## Unreleased

- Add `inbox --source gmail` for read-only tracking of application updates forwarded from a configured address, with dry-run previews and an ambiguity review file.

- Add read-only Outlook rejection tracking: `outlook-auth` (device-code sign-in, `Mail.Read` only) and `inbox` record clear rejection emails for applied jobs and queue unclear ones in `out/inbox_review.md`. The daily run scans when `data/outlook.yaml` exists.
- Queue alert-email job links on sites jobbot does not fetch (Dice, LinkedIn, Indeed, Workday) in `out/alerts/needs_description.md` and MCP `postings_to_add` instead of dropping them. `discover` and the daily log name the browse pages and queued links each run leaves uncovered.
- Search job sites jobbot must not fetch (Dice, aggregators) through the assistant's browser: `browse:` pages in `companies.yaml`, MCP `pages_to_browse`, and the `job-board-search` playbook. `boards --from FILE` and MCP `boards_from_links` turn Greenhouse, Lever and Ashby links on those pages into `companies.yaml` lines.
- Record the exact submitted résumé by archive version or file. Keep the matching tagged source for wording reuse; never substitute a newer draft during interview prep. Application and follow-up writes are atomic, and SQLite prevents new duplicate application actions without altering existing history.
- Preserve manual skips across scoring and drafting until explicitly undone. Show unanswered application questions in the needs-input queue, CLI, dashboard, and daily report.
- Apply the salary floor on posting refresh and before drafting, including pay-only changes and structured zero ceilings. Unknown pay remains eligible.
- Report scored, pending, stale, and failed fit work consistently in the CLI and daily runner. Reinstall the timer to treat manual-task exit 3 as an expected pause in systemd.
- Use Carbon Robotics' Ashby board, honor Python dependency markers in `doctor`, and move packets with missing files out of the ready queue without changing their recorded history.

## 1.1.0 — 2026-12-02

Personal files now live outside the checkout, plus new sources, cheaper scoring and better tracking:
- **Discovery:** SimplifyJobs lists, board suggestions, cross-source duplicate merging, automatic closing of dead postings, and Workday postings added through the assistant.
- **Scoring:** a no-AI pre-screen so `fit --top N` spends model calls on the best jobs.
- **Applications and tracking:** résumé versions per job, interview prep packets, outcome rates in `weekly`, and an MCP server.
- **Notes:** Obsidian notes that are two-way but safe.
- **Operations:** `doctor`, a hash-checked lock file, a systemd daily timer, and encrypted backups.

**Upgrading from 1.0.0:** run `python jobbot.py migrate-private` once to move your profile, tracker and packets to `~/jobbot-data` (never overwrites), then `python jobbot.py privacy --install-hook` and `python jobbot.py doctor`. Existing trackers gain their new columns automatically.

- The pre-push privacy hook no longer rescans already-published history when you push a new branch or tag: it now receives the remote name and skips commits that remote already has (per its remote-tracking refs); with no configured remote name it still scans everything. `doctor` warns about a pre-push hook installed before this change; re-run `privacy --install-hook`.

- The pre-screen no longer crashes on malformed data: a non-object `parsed_json` or a non-numeric `max_years_experience` / `min_years_experience` (e.g. `"three"`, `"5+"`) is ignored, and if ranking still fails, `fit --top N` warns and scores the top N by pay instead.
- Interview prep packets flag likely-question answers and gap replies that cite no profile fact (*no cited evidence: check before you say it*) instead of presenting them as if backed by evidence.
- Scheduled runs load the private `.env` (`EnvironmentFile=`), `schedule --install` refuses API mode without `ANTHROPIC_API_KEY` there, a run where every fit call fails exits 2, and unit files handle checkout paths with spaces or apostrophes.
- Backups are atomic: encryption writes a `.partial` file renamed only on success, any failure or interrupt removes it, files that vanish mid-walk (locks, journals) are skipped and logged, and `tracker.db` is archived from an SQLite online-backup snapshot so concurrent writes cannot corrupt the copy.
- A posting that closes and comes back unchanged returns to its previous stage with its fit kept (recorded in an `auto_closed` action), and a reopened changed posting you had skipped stays skipped. Board polls now deactivate every row whose public URL is on the polled board, whichever source found it, plus the board's own career-site (`?gh_jid=`) rows, which were previously never deactivated.
- Harden unattended runs: `run_daily.py` holds a lock so a scheduled and a manual run cannot interleave, an unexpected crash in one stage is logged and the other stages still run (exit code 2 afterwards), one malformed job no longer stops `fit` on the backlog, and tracker connections wait up to 30 s for a busy database instead of failing.
- Add encrypted backups (`python jobbot.py backup [--to DIR] [--recipient KEY | --passphrase-file F] [--verify]`): tar is streamed into gpg or age, never written in plaintext, output mode 600, destinations inside the checkout, the private folder or a git repository refused. `doctor` now warns about unencrypted archives and data copies in the backup folder, missing or month-old backups, and stray copies of private jobbot files in Downloads, Desktop or Documents.
- Obsidian becomes two-way, safely: each note gets a user-owned `i_applied` checkbox property (set once, never overwritten). Ticking it, or a `- [x] Applied` task outside the generated block, only produces a reminder in the CLI, `run_daily.py` and the dashboard to run `mark-applied`, which records the exact résumé sent.
- Add an interview prep packet (`python jobbot.py prep JOB_ID [--force]`, new `interview-prep` skill), available once an interview is recorded. It reads the posting, the résumé recorded at `mark-applied` and verified facts; code removes unknown fact IDs, drops stories without evidence and clears non-verbatim posting quotes. `outcome … interview` now points to it.
- The weekly review now reports outcomes: reply, interview and offer counts, median days to first reply, and reply and interview rates by source, pay band, résumé version and role type, with small samples (under 5) marked. Rejections count as replies; role-type matching no longer builds SQL from profile titles.
- Pick a résumé version (perception, RL, robotics software or ML) for every scored job from posting keywords, title weighted highest, with a manual override (`python jobbot.py version JOB_ID [FAMILY|auto]`, `version --all`) that survives re-scoring. `master --for JOB_ID` renders the chosen one-pager. Stored in new `resume_family` columns, added to existing trackers on connect.
- Add `python jobbot.py boards [--top N] [--all]`: Greenhouse, Lever and Ashby boards seen on the Simplify lists but not in `companies.yaml`, ranked by target matches, with YAML lines to paste. Companies already configured under a different board are flagged as probably moved.
- Let a connected assistant add Workday and company-site listings without scraping: the MCP tool `postings_to_add` returns the still-untracked Simplify queue (`out/simplify/needs_description.json`, cleared when empty), the assistant reads each page in its own browser, and `add_job` takes the verbatim text. `add_job` now accepts a requisition ID and refuses bot-check, login-wall and closed-posting pages and non-https URLs. New playbook `workday-postings.md`; `prescreen`, `dedupe`, `doctor` and `fit --top` join the MCP allow-list.
- Merge duplicate jobs found by several sources (`python jobbot.py dedupe [--dry-run]`). A public posting is recognized however it is linked (ATS URL or a career site's `?gh_jid=`), and company spellings are compared loosely; same company, title and compatible location count as a likely match. Different postings or requisitions are never merged, clusters cannot chain through a vague row, and groups where more than one row has documents or actions are left for you. Discovery merges strong matches automatically and no longer reports a merged row as new.
- Close tracked jobs when their Simplify listing is marked closed, when a Simplify-sourced job drops off every list (only when every list downloaded), or when its Greenhouse/Lever/Ashby posting is gone (rechecked every `verify_days`, default 3). Greenhouse, Lever and Ashby postings are rechecked live before a list-based closure. Recorded outcomes are kept; a listing that returns reopens the job.
- Add `python jobbot.py schedule [--install|--remove]`: a systemd user timer that runs `run_daily.py` daily (default 08:00, `Persistent=true`, default arguments `--no-packets --fit-top 20`). Arguments are restricted to `run_daily.py` flags; the unit sets `JOBBOT_HOME` and unsets the ROS `PYTHONPATH`.
- Add `requirements.lock`: exact, hash-checked versions of every runtime and development dependency (resolved on Python 3.10, full test suite verified in a clean environment). CI installs it on 3.10 and the newest allowed versions on 3.12; `doctor` warns when the installed packages drift from it.
- Add `python jobbot.py doctor`: one read-only report on installed packages, PDF renderers, private-folder permissions and location, profile fact references and publications, upcoming or passed `planned_submission` dates, privacy hooks (including a stale interpreter path), tracker integrity, pending tasks and the API key. Exits 1 on any failure.
- Add a no-AI pre-screen (`python jobbot.py prescreen`) that ranks the unscored backlog by target titles, keywords, profile skills and required years; `fit --top N` and `run_daily.py --fit-top N` score only the best N, so model calls go to the strongest matches. It orders work and never skips a job.
- Add an Obsidian connector (`python jobbot.py obsidian`, configured in the private `data/connectors.yaml`): one note per job plus a dashboard, user text and frontmatter preserved, notes found by `jobbot_id`. Strengths are opt-in; vaults inside a git repository are refused unless `allow_git: true`.
- Add a dependency-free MCP server (`python jobbot.py mcp`, setup via `mcp-config`) with tools to list and read jobs, read and answer manual-mode tasks with schema validation, add pasted postings, and run an allow-list of safe commands. Applying, sending, outcomes, approvals and the spreadsheet are not exposed.
- Add the SimplifyJobs GitHub lists (new grad, internships) as an opt-in discovery source (`simplify:` in `companies.yaml`, `python jobbot.py simplify [--dry-run]`). Greenhouse, Lever and Ashby links are fetched in full; other hosts go to `out/simplify/needs_description.md` with an `add-jd` command. The list JSON is cached with ETags.
- Location targets now respect the state or country: `Cambridge, MA` no longer matches `Cambridge, UK`, and `Remote US` no longer matches `Remote in Canada`.

- Move all personal files (profile, answers, tracker, packets, `models.yaml`, `.env`, papers) out of the checkout into `~/jobbot-data` (`JOBBOT_HOME` overrides), created mode 700. `migrate-private` moves an existing layout and never overwrites; `privacy --install-hook` now adds a pre-commit scan too, fails closed without a profile, and reports private files left in the checkout or a private folder inside a git repository.

- Avoid treating the language standard in "C++17 Ceres sliding-window backend" as an achievement count; retain checks for measured units and plural counts.

- Support explicit compact LaTeX layout preferences: body size, margins, tighter spacing, inline education honors and natural skills wrapping. Preserve existing defaults.

- Print research advisors in experience headings ("Title, advised by …") from a new public `advisor` profile field, in both Typst and LaTeX; `verifier` stays private, and advisor names join the privacy scan.
- Add standing result-framing rules to tailored and master drafting and editor review: no pending results or placeholders, metrics defined with their comparator, outcomes for task-only bullets (or a recorded evidence request), idea-first research projects that claim the idea only with supporting facts, and finding-first framing.
- Print education `honors` (scholarships, awards) under the degree in Typst and LaTeX.
- Bold the candidate's own name in publication author lists with `self_name`; add an optional publication `note`.
- Add a code-rendered Publications section (Typst and LaTeX) with status wording derived from the profile; a passed `planned_submission` date fails checks until the status is updated, and publication titles join the privacy scan. `research_paper/` is ignored and treated as a private path.
- Extend result framing: keep baselines a fact supplies, keep or omit tuned-on-test results rather than hide the caveat, state the candidate's part in team awards, and use unambiguous skill names.
- Add `resume_exclude: true` for profile entries that must never reach a resume; tailoring, master drafting and packet writing drop them in code.
- Add the `pending_results` check, which fails packets (and tagged batch resumes) that print a placeholder or an in-progress evaluation as a result.
- Add a persistent assistant preference and combined playbook for delivering verified contacts, sources and outreach drafts with future resume requests and batch ZIPs.
- Apply evidence-bounded XYZ guidance to tailored and master-resume drafting and editor review; allow approved wording to be rephrased without losing facts, caveats or candidate review.
- Use a dynamic release badge; permit only the configured public repository's badge URL in privacy scans.
- Vary fictional reader scores, show review rounds before the packet result in the GIF, and retain demo validation when Python runs with optimization.
- Show a supported wording revision across two real offline-demo panel rounds; include the reviewer feedback and redraft in the README recording, with fixture scores clearly labeled.

## 1.0.0 — 2026-11-17

### Correctness and reliability

- Preserve currency-anchored pay ranges after level/band/tier/step labels; a dollar sign on a later endpoint cannot anchor an earlier table number. Keep valid shared-code and trailing-USD ranges.
- Treat total-compensation/OTE labels before base-pay explanatory wording, and keep delimiter commas outside monetary amounts.
- Normalize numeric and spelled-out ordinal ranks after ranking verbs and before “of N,” so unrelated cardinal values cannot supply rank evidence and equivalent honest ranks compare consistently.

- Distinguish degrees of freedom from angles; check hyphenated rankings, placement verbs, half-dozen counts, and large number words without a following noun.
- Honor bracketed and trailing-only currency codes, keep foreign ranges separate from US pay, and retain base ranges that explicitly exclude bonus or equity.
- Keep all outreach failures in the check report and log every failing check's count and report path instead of truncating diagnostic wrappers.
- Run the full CI suite even when the separate regression-corpus step fails.
- Require documented tool/version pairs for version exemptions; preserve percentages and count nouns, and prevent version-label source numbers from supporting unrelated metrics.
- Check bare-word team/mentorship counts and ordinals in ranking contexts. Keep technical version modifiers distinct from deployment counts.
- Classify salary ranges independently so bonus mentions cannot suppress base pay; exclude RSUs/OTE/equity and preserve currency metadata during ATS fallback.
- Use a shared diagnostic formatter for reflected source/document fields. Allow one day of application-date timezone slack and treat whitespace dates as blank.
- Gate CI on fixed positive/adversarial sentence corpora and authored/public salary snapshots before the full suite; retain regression expectations for future changes.

- Check spelled-out quantities in measurement/count context while allowing procedural one-at-a-time wording, verified tool versions, supported document counts, and cited education dates in calendar/graduation prose. Detect plural dozens, “by half,” and “order of magnitude.”
- Wrap source questions, live titles, and restriction quotations as untrusted excerpts within deterministic diagnostics. Print only declared application questions verified against posting text; block unknown labels and missing question provenance.
- Keep annual-sized pay from being multiplied by monthly payment cadence; exclude stipends, allowances, and bonuses from base-pay ranges. Preserve salary ranges followed by `M&A` or `B.S.` labels.
- Reject future application dates, print collected sheet errors from the CLI, and cap hidden saved edits at 1,000 meaningful rows. Preserve overflow notes in an ignored private JSON archive.
- Use an offline Public Suffix List for contact-source domains, distinguishing separate `co.uk` publishers while retaining independent private-hosting tenants.

- Exempt ordinary idioms such as “one of” and “zero-copy” without exempting actual zero/one measurements. Expand compact/scaled numbers, dozen counts, and common multipliers; distinguish currency from distance and comma-separated years from grouped thousands.
- Preserve feedback origin: candidate requests and deterministic check failures remain actionable; reviewer and panel suggestions are wrapped as untrusted data.
- Parse salary ranges followed by `m/w/d` or `M-F`, annualize monthly pay, and exclude `mm`/`mil` funding suffixes. Fall back to posting text for invalid or zero-ceiling board ranges.
- Match paragraph rewrites by stable source identity; preserve omitted paragraphs and reject duplicate identities. Deduplicate resume entries, protect LaTeX bracketed bullets, and stop rejected panels without actionable revisions.
- Preserve Greenhouse EU hosts, isolate malformed ingested postings, and scope missing-posting detection to each board.
- Keep spreadsheet collection read-only and honor entered application dates for recorded actions and follow-up schedules. Write refreshed tokens atomically with private permissions; normalize whitespace in privacy identities and recognize Unicode/slash phone separators.
- Scope education dates to verified education labels and cited calendar/graduation prose, bind counts to recognized nouns, and check unquoted question labels for numerical assertions. Numerical provenance remains a bounded check rather than proof of a claim's meaning.

- Restrict generated skill headings to profile labels; flatten claim text and remove model-supplied citation tags, including recursively exposed nested tags, before rendering and checking.
- Preserve saved answer-bank wording even when the writer also cites facts; decode restriction quotations before comparing them with postings.
- Keep posting data and its derivatives untrusted while treating candidate revision requests and deterministic check failures as actionable requirements bounded by verified facts. Retain candidate requests throughout revision rounds.
- Ignore funding ranges with million/billion suffixes; preserve zero salary bounds, enforce the salary floor for a disclosed zero ceiling, and display maximum-only pay in spreadsheets.
- Require passing reader verdicts for panel approval; an empty revision plan or editor flag cannot waive rejection.
- Preserve manual skips and recorded fit scores when postings change. Allow recording an application after an automatic closure and continue spreadsheet imports after row errors without losing edits.
- Filter skipped, blocked, and closed spreadsheet rows on refresh; preserve their notes and dates in a hidden worksheet and restore them if the job returns. Keep failed application recordings visible for correction.
- Handle malformed contact URLs, people-search failures, posting-fetch failures, wrong-section entry IDs, and revoked Gmail tokens.
- Match exclusions and contact identities as whole phrases; distinguish independent GitHub Pages tenants.
- Check fractional quantities, English cardinal and decimal number words, multiplicative wording, and hyphenated measurement units; keep entry dates from supporting achievement numbers.
- Honor disabled summaries in Typst, preserve comparison operators in approved wording, render external dashboard content as plain text, and use UTC calendar dates consistently.
- Distinguish Greenhouse public postings that share an internal requisition, preserving existing application history by public URL during migration.
- Handle missing salary bounds and shared-unit ranges such as `$120–150K`.
- Convert provider failures, missing text, and invalid JSON into recoverable workflow errors. Record input/output/cache token counts.
- Preserve later daily-run stages when an expected discovery or fit error occurs.
- Recheck automatically closed postings and reopen rediscovered roles without overwriting recorded outcomes.
- Quote paused commands correctly and validate job paths and evaluation arguments.
- Compare actual evaluation packet directories and isolate evaluation logs, tasks, and databases.
- Make dashboard browsing read-only and protect recorded application states from draft controls.
- Require explicit interactive Gmail authorization before unattended alert ingestion.

### Input and privacy checks

- Block the private spreadsheet notes archive (`data/applications.edits.json`) in outgoing commits, including forced additions of this ignored file.
- Ignore root-level PDFs without naming private files; protect runtime logs and Streamlit secrets and detect phone separator variants.
- Install the privacy hook with the current Python interpreter and distinguish scan failures from detected private data.
- Escape untrusted data wrappers and separate posting warnings from generated-output contamination checks.
- Validate contact-source addresses and every redirect; pin connections to approved public IPs and bound response sizes.
- Inspect committed contents in every outgoing commit before push, independently of the working tree.
- Extract PDF text and metadata, flag uninspectable documents and binaries, and record reviewed synthetic media hashes.

### Contributor experience

- Consolidate review fixes here and remove internal process notes from public documentation.
- Preserve API mode for existing model configurations; use the explicit manual example when local configuration is absent.
- Ship `models.example.yaml` and retain ignored local `models.yaml` settings; point the CI badge at `main`.
- Add an MIT license and Python 3.10/3.12 CI with Typst and PDF tools.
- Require Streamlit 1.49 or newer for the dashboard's `width="stretch"` API ([release notes](https://docs.streamlit.io/develop/quick-reference/release-notes/2025#version-1490)).
- Document manual task answering in AGENTS.md and CLAUDE.md.
- Replace project-derived examples with clearly fictional fixtures and use an 11-point Typst body.
- Add an isolated offline CLI demo with recorded answers, a real PDF preview, captured terminal output, and clearly labeled fixture review scores.

## Earlier fixes

- Save immutable document versions and submitted résumé hashes.
- Resume manual packet builds with durable checkpoints and bounded review rounds.
- Enforce required letters/questions and preserve approved answer-bank values.
- Keep unresolved eligibility questions distinct from quoted disqualifying restrictions.
- Require each reader to meet a configured panel target; retain raw findings and artifact hashes.

## Validation

The revised suite passes **720 tests**, including the fixed numerical and salary corpora, adversarial claim-generation cases, the offline CLI demo, actual PDF rendering and extraction, a Streamlit dashboard integration check, outgoing-history privacy scans, network-target restrictions, and application-state regressions. This local run used Python 3.13 with a LaTeX compiler available. The synthetic demo also passes all 11 packet checks. GitHub Actions is configured for Python 3.10 and 3.12; hosted run status is reported by the workflow badge.

## Known limits

- Fact IDs and numeric matching establish provenance and detect specific mistakes; they do not prove the meaning or truth of every claim.
- Built-in review personas are text-only AI assessments, not employer decisions. Inspect the actual PDF separately.
- Salary extraction, location matching, and source-domain independence remain approximate.
- There is no enforced API spending budget or concurrent packet-build lock.
- Manual tasks require an assistant or person to supply answers. Real applications and recruiter outreach remain manual.
- Privacy checks use known identifiers and configured secrets; they cannot inspect every unknown secret, hosted cache, fork, or prior clone.
