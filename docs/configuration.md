# Configuration guide

Run `python jobbot.py init`, then replace the illustrative content in `data/profile.yaml` and `data/answers_bank.yaml`. Both live in the private folder `~/jobbot-data` (or `$JOBBOT_HOME`), outside the code checkout; every `data/` and `out/` path below refers to that folder. The tracked [example profile](../data/profile.example.yaml) shows the base structure.

## Candidate profile

| Section | What to supply |
| --- | --- |
| `person` | Contact details and absolute HTTPS links to your professional pages. |
| `authorization` | Actual work authorization, sponsorship needs, eligibility, availability, and location preferences. Use `unsure` where appropriate. |
| `education` | Degrees, dates, coursework, and optional GPA and thesis details. |
| `facts` | Verified claims with unique fact IDs, evidence references, and metrics. |
| `experience` | Accurate titles, organizations, dates, and associated fact IDs. |
| `projects` | Relevant projects, your contribution, dates, associated facts, and public links. |
| `skills` | Skills with an honest level and evidence references. |
| `targets` | Titles, seniority, locations, keywords, fit threshold, and salary floor. |
| `preferences` | Document format, length, content, review, and disclosure settings. |
| `networking` | Professional affiliations, contact limits, and permitted channels. |

Store more evidence in the profile than will fit on a résumé. The writer selects relevant entries for each posting. A metric set to `null` is unavailable; do not replace it with an estimate. Distinguish completed evaluations from ongoing tests and planned submissions from published papers.

For team projects, state what you personally implemented. For benchmarks, record the dataset, split, baseline, measurement scope, and limitations. Use structured metrics, e.g. `metrics: {validation_miou: {value: 72, unit: "%", aliases: ["mIoU"]}}`. In claims that cite that fact, use the matching metric name and unit. A fact can specify `caveats: ["held-out", "synthetic"]`; each cited claim must retain those phrases. `disclosure: private` excludes the fact from resume drafting and blocks its use in tagged claims. Keep confidential results out of material supplied to model services.

## Résumé and cover-letter preferences

To lock the V9 one-page layout for this profile, set `preferences.resume_style: v9`. It fixes 9 pt TeX Gyre Heros, 0.4-inch margins, Summary → Education → Experience → Projects → Publications (when cleared) → Technical Skills, no Awards, and the verified base skills groups. Job tailoring changes evidence and orders skills within each group; it cannot change those presentation settings. Checks require a cited summary and exactly four projects with two distinct bullets each. The V9 renderer requires LaTeX rather than silently substituting Typst. Master PDF exports use the same contract and withhold a PDF if the saved source cannot meet it; the master YAML remains your full evidence bank.

Add the settings you need under `preferences` in your private profile. This example is not the default for every installation:

```yaml
preferences:
  resume_format: latex
  resume_pages: 1
  resume_font: sans                  # sans | charter
  resume_presentation: research      # research | classic
  resume_summary: false
  resume_compact_education: true
  resume_coursework: true
  resume_coursework_in_education: true
  resume_skills_last: true
  resume_min_projects: 4
  resume_min_project_bullets: 2
  resume_max_bottom_blank_in: 1.6
  cover_letter: requested            # requested | always
  cover_letter_max_words: 300
  panel_min_score: 9.0
  panel_strict_rubric: true
```

Choose content minimums that your verified inventory can support. Checks enforce minimum distinct projects and bullets; they do not create missing evidence. The bottom-blank limit measures inches from the lowest text baseline to the page edge, including the margin.

The LaTeX template uses an 11-point body and single line spacing. It supports compact education entries, coursework within education, and skills placed after projects. `resume_skill_groups` groups selected skills under display categories. `resume_auto_add_skills: true` opts into adding supported posting matches; leave it false to retain the writer's selection.

Use optional `awards` entries with candidate-approved `text` and a list of supporting `facts` IDs. They render as a compact section near Education and retain citations in the private tagged source. Matching education honors are not duplicated. Set `preferences.resume_show_awards: false` to hide the Awards section and those matching honors without deleting the source records. Mark private or omitted entries `resume_exclude: true`.

To group consecutive roles at one employer, set their shared `employer` and distinct `team` fields explicitly. Preserve original organizations, titles, and dates; the renderer does not infer shared employers from similar names. Use an optional, candidate-approved `resume_title` for a descriptive label that preserves the role's scope and level. The profile's original `title` stays unchanged.

Set `advisor` on a research role to print it in the heading, for example `Vision Lab | Student Researcher, advised by Prof. A. Lee`. Hiring managers in research often recognize a PI before a lab acronym. `advisor` is public résumé text; `verifier` stays a private note and is never used as an advisor. Add `resume_exclude: true` to an experience or project entry to keep it off every résumé and master draft; code drops it even if a writer selects it.

List papers under `publications` (see the commented example in `data/profile.example.yaml`). Code renders a Publications section after Education and before Awards, and writes the status itself: "In preparation for", "Submitted to", "Under review at", "Accepted to", or the venue alone once published. Writers cannot change that wording. When `planned_submission` has passed and the status is still `in_preparation`, the `required_content` check fails until you update the status. Publication titles count as private identifiers in the privacy scan, and unpublished drafts belong in the private folder's `research_paper/`, which Git never sees. Mark a paper `resume_exclude: true` or `disclosure: private` to keep it out of the résumé, writer input, and packet deadline checks. Set `preferences.resume_publications_in_projects: true` to place visible citations inside Projects. Alternatively, set `preferences.resume_publications_after_projects: true` for separate Projects, Publications, and Technical Skills sections in that order. A publication that is not cleared for the résumé never creates a heading or project label. The candidate's configured `self_name` remains bold, and the visibility rules still apply. Set an optional `project_ref` on a publication to show its verified venue and status next to that project’s heading, without moving the full citation out of Publications. Confirm disclosure permission and venue anonymity requirements before listing work that isn't public.

Every résumé follows the result-framing rules in `agents/tailor.py` (`RESULT_FRAMING_GUIDANCE`) and `skills/tailor/SKILL.md`: pending results and placeholders stay off the page, unfamiliar metrics carry their definition and comparator, task-only bullets need a supported outcome or a recorded evidence request, research projects lead with the idea, and the idea is claimed only when a fact establishes it. The `pending_results` check fails a packet that prints a placeholder or an in-progress evaluation as a result.

Use `resume_disclosure_constraints` for editorial guidance, and `resume_disclosure_forbidden_phrases` (a list) to reject literal phrases in outgoing drafts. A phrase check does not detect every paraphrase. Source facts still need to be suitable for the model service you use. Review the final PDF and extracted text after a configuration change.

## Reusable wording and master résumés

`python jobbot.py approve JOB_ID` promotes a packet's bullet wording into local `data/approved_bullets.yaml`. Future drafts can reuse approved wording while adapting the selection to each job.

The optional `data/master_resume.yaml` stores source bullets by role family:

```bash
python jobbot.py master --draft
python jobbot.py master --family perception
```

Drafting a master can require an AI task. Rendering an existing master does not require a new writing call. With V9, the default master PDF uses the first saved family rather than exporting a full multi-page CV. Families include `perception`, `rl`, `robotics_swe`, and `ml`; use `python jobbot.py master --help` for the full CLI choices. Master text is source material, not an independent quality endorsement.

Each scored job also gets a résumé version: the family whose keywords best match the posting (title weighted highest). `python jobbot.py version JOB_ID` shows the choice and its keyword scores, `version JOB_ID rl` overrides it (kept through re-scoring), `version JOB_ID auto` drops the override, and `master --for JOB_ID` renders that family's one-pager. The weekly review reports outcomes by version.

## Reviews and model calls

Configure mode and models in local `models.yaml`, copied from the tracked [example configuration](../models.example.yaml) by `init`. Without a local file, the example supplies the defaults (`mode: manual`). An existing local file without `mode` uses API mode; set `mode: manual` explicitly to queue local tasks. Unknown mode values are errors. In manual mode, task files and answer schemas are saved under `out/tasks/`; complete the answers in a coding-assistant session, validate them, and rerun the original command.

The panel's minimum score is an editorial gate. A high average cannot override a reader below the configured threshold. If stronger evidence is needed, the pipeline stops rather than inventing a result. See [the review guide](resume-review-loop.md) for scoring and visual-review limitations.

## Contacts with resume requests

To ask the assistant to include professional contacts and outreach drafts whenever
you request a resume or application batch, save this preference in your private
profile:

```yaml
networking:
  include_with_resume: true
  max_contacts_per_company: 3
  channels: ["email", "linkedin_message"]
```

The assistant follows the [combined delivery playbook](../skills/jobbot-mode/playbooks/resume-with-contacts.md).
The delivery README links the contact sheet, verification sources and dates, related
jobs and short message drafts. Batch ZIPs include these companion files. Missing or
unverified contacts are reported explicitly; they do not prevent delivery of a
completed resume. Contact limits and existing outreach history still apply.

This is an assistant-workflow preference. The standalone CLI commands remain
separate: `python jobbot.py packet JOB_ID` prepares documents, and
`python jobbot.py outreach JOB_ID` researches contacts and drafts messages. Nothing
is sent automatically. Two independent professional sources must confirm each
contact; LinkedIn may be a contact route but is not a verification source. Use only
published professional emails and never infer affiliations or contact details.

## Optional integrations

- **Gmail alerts:** use a read-only OAuth client, save credentials in ignored `data/credentials.json`, and run `python jobbot.py gmail-auth` interactively. Label alerts `jobbot/alerts`. Scheduled discovery only uses existing credentials and never opens a browser. Board discovery can run with `--no-alerts`. Greenhouse, Lever and Ashby links in alerts are fetched in full. Job links to Dice, LinkedIn, Indeed or Workday are never fetched: they collect in `out/alerts/needs_description.md` (MCP `postings_to_add`) for 21 days or until tracked, so you or your assistant can paste them.
- **Forwarded Gmail application updates:** Enable the Gmail API in a Google Cloud project, configure its OAuth consent screen (add your Gmail account as a test user if in Testing), then create a **Desktop app** OAuth client. Download the client JSON to `data/credentials.json` inside your private Jobbot workspace. Run `python jobbot.py gmail-auth` and consent with the Gmail account receiving the forwards. That grants `gmail.readonly` access; Gmail does not offer a sender-only OAuth scope. Jobbot filters the scan to the configured sender and cannot send, delete, or label mail with that scope.

  In private `data/gmail_inbox.yaml` set:
  ```yaml
  account: candidate@gmail.com
  forwarder: candidate@university.example
  ```

  Preview with `python jobbot.py inbox --source gmail --dry-run` (last 60 days by default; change with `--days N`). Then run `python jobbot.py inbox --source gmail` to update the tracker. This command is manual, not part of the daily run. It records clear replies (`responded`), interview invitations (`interview`), offers (`offer`), and rejections (`rejected`) when an inline forward identifies a single tracked company and role or requisition ID. It does not mark you as having accepted an offer. Uncertain updates go to `out/gmail_inbox_review.md`; use `python jobbot.py outcome JOB_ID STATUS` to record a reviewed outcome. The recipient account is verified before scanning. If your Outlook rule redirects messages under the original recruiter’s From address instead of sending them from `forwarder`, this scan will not see them.
- **Outlook rejections:** `python jobbot.py inbox` marks an applied job `rejected` when your Outlook (Microsoft 365, including university accounts) receives a clear rejection for it. Setup:
  1. In the Azure portal, open App registrations, choose New registration, pick "Accounts in any organizational directory" (or your university only), and add the redirect platform "Mobile and desktop applications". Under Authentication, set "Allow public client flows" to Yes. Under API permissions, keep only Microsoft Graph delegated `Mail.Read` (`User.Read` may stay).
  2. Save `data/outlook.yaml` with `client_id: <Application (client) ID>`. Optional: `tenant:` (default `organizations`) and `folders:` (default `[inbox]`; add `junkemail` or the name of a folder your Outlook rule files job mail into).
  3. Run `python jobbot.py outlook-auth` and enter the code at microsoft.com/devicelogin. If it says admin approval is required, your university blocks user consent; ask IT, or forward job mail to Gmail.
  4. Try `python jobbot.py inbox --dry-run`, then `inbox`. The daily run scans automatically once `outlook.yaml` exists.

  Guarantees: read-only (`Mail.Read`; tokens with send or write permissions are refused, and every Graph request is a GET). Only sender, subject and date are screened; a body is downloaded only when the sender or subject names a company you applied to. A job is recorded only for a clear rejection matching exactly one applied, responded or interview job; anything else goes to `out/inbox_review.md`. Actions are logged with actor `outlook`.
- **SimplifyJobs lists:** add to `data/companies.yaml`:
  ```yaml
  simplify:
    lists: [new_grad]          # new_grad, internships, or "Owner/Repo" in the same format
    max_age_days: 30
    categories: [AI/ML/Data, Software, Hardware]   # optional
    verify_days: 3             # recheck open Simplify postings on their ATS this often
  ```
  Listings pass your target titles, keywords and locations first. Greenhouse, Lever and Ashby links are fetched in full and enter the tracker with source `simplify`. Other links (Workday, company sites) are listed in `out/simplify/needs_description.md` with a ready `add-jd` command; jobbot does not scrape those sites. With the MCP server connected, your assistant can work through that queue for you (`postings_to_add`, then `add_job` with the description it read in its own browser; see `skills/jobbot-mode/playbooks/workday-postings.md`). `python jobbot.py simplify --dry-run` counts matches; `discover --no-simplify` skips the lists.

  `python jobbot.py boards` lists Greenhouse, Lever and Ashby boards that post on the lists but are missing from `companies.yaml`, ranked by listings matching your targets, with ready YAML lines. A configured company now posting from another board is flagged `MOVED?`: its entry probably polls an abandoned board.

  Each run also closes tracked jobs whose listing Simplify marks closed, jobs added from Simplify that left every list (never when a list failed to download), and Simplify jobs whose Greenhouse/Lever/Ashby posting is gone. Postings on those three ATSs are rechecked live before any list-based closure, so Simplify alone never closes a live posting. Jobs you applied to keep their status and only become inactive; a closed posting that returns is reopened.
- **Job sites jobbot cannot fetch (Dice, aggregators):** list their search pages in `data/companies.yaml`:
  ```yaml
  browse:
    - {name: dice, url: "https://www.dice.com/jobs?q=entry+level+robotics+engineer"}
  ```
  jobbot never requests these pages: Dice forbids robots on its search results and other boards sit behind bot checks. On request, a connected assistant opens each one in its own browser, ingests postings that link to Greenhouse, Lever or Ashby, and adds the rest with `add_job` under the page's `name` as source (`pages_to_browse`; see `skills/jobbot-mode/playbooks/job-board-search.md`). `python jobbot.py browse` lists the pages; `discover` and the daily log end with a reminder of the pages and queued alert links that the run did not cover.

  `python jobbot.py boards --from page.html` reads a results page you saved (or any text with links, `-` for stdin), checks each linked Greenhouse, Lever or Ashby board against its public API, and prints `companies.yaml` lines for boards you do not poll yet. Once added, daily discovery covers those companies with no browser. The MCP tool `boards_from_links` does the same for links your assistant collected.
- **Obsidian:** create the private `data/connectors.yaml`:
  ```yaml
  obsidian:
    vault: ~/Documents/Vault      # the folder opened as a vault
    folder: Jobs
    statuses: [shortlisted, ready_for_review, needs_input, applied, interview, offer]   # optional
    include_strengths: false      # strengths quote your evidence; off by default
  ```
  `python jobbot.py obsidian` writes one note per job (details, pay, fit gaps, quoted restrictions, links to packet PDFs) and `_jobbot Dashboard.md`; `run_daily.py` refreshes them. jobbot owns its frontmatter keys and the block between its markers; your own text, tags and extra keys are kept, and notes may be renamed or moved inside the folder. A vault inside a git repository is refused unless you set `allow_git: true`. Anything that indexes or syncs your vault will see these notes.

  Each note gets an `i_applied` checkbox property that belongs to you. Ticking it (or a `- [x] Applied` task in your own notes) makes the next sync print, and list on the dashboard, a reminder to run `python jobbot.py mark-applied JOB_ID --list-resumes`, then record the version or PDF you actually sent. The note never records the application.
- **Discord:** set `DISCORD_WEBHOOK_URL` in the environment or ignored `.env` file. `python -m agents.notify --help` documents explicit updates and supported media attachments. Keep candidate data and credentials out of messages.
- **Spreadsheet:** `python jobbot.py sheet` refreshes `data/applications.xlsx`. Review edits to application-status fields before refreshing; the integration can record entries marked as applied. When a PDF is on file, enter its archived version (e.g. `v1`) or `none` in **Submitted résumé** before refreshing. Skipped, blocked, closed, and below-floor rows disappear from the active sheet; their editable values remain in the hidden `Saved edits` worksheet and return if the job is reopened. A failed application recording stays visible for correction and prints an error to stderr. `Date applied` accepts an Excel date or `YYYY-MM-DD`; it sets the application event date and the ten-day follow-up date. Collection does not create directories for jobs without packets.
- **Daily runs:** use `python run_daily.py --help` to control packet count and discovery sources. Manual mode queues tasks for your assistant; it cannot answer them unattended.

Return to the [README](../README.md).


For a Greenhouse board hosted in the EU, set `region: eu` beside its `ats: greenhouse` and `slug` in local company configuration. The default region is `us`. Imported EU posting URLs retain their regional API and public hosts. Board refreshes deactivate only postings belonging to that board, even when several boards use the same company name.


Application dates may be at most one day ahead of UTC today to accommodate local timezones; later dates are rejected. Whitespace-only date cells are blank. The sheet command prints row errors to stderr and leaves failed imports available for correction. The hidden `Saved edits` tab keeps at most 1,000 meaningful filtered rows; default blank/“No” rows are discarded. Overflow notes and dates are preserved in a private `applications.edits.json` beside the workbook, merged back during refresh, and excluded from Git. Keep that archive with the workbook when moving it.

Include the actual application-question wording in the posting source when importing a JD. Question labels must match both the declared question list and that source; the writer omits invented labels and checks report missing provenance. Numerical checks recognize verified tool/version labels and cited education calendar dates, while continuing to check unrelated measurements on the same line.


A version label must be present with its tool in a cited fact or profile skill, such as `Python 3.10` or `CUDA 12`. A tool name alone does not authorize any number following it. Percentages and deployment/count phrases remain subject to evidence checks. Explicit CAD/AUD/EUR amounts and foreign-currency ATS ranges are left unlisted in the USD pay fields rather than converted or relabelled. Bonus, equity/RSU, OTE, and stipend ranges are excluded from base-pay aggregation.

### Candidate-requested compact LaTeX layout

Defaults remain 11 pt and 1.8 cm margins. Explicit candidate requests may override
these without changing the default for other profiles:

```yaml
preferences:
  resume_font: sans               # TeX Gyre Heros; charter remains the default
  resume_body_font_size: 9        # 9–12 pt; never shrink automatically to fit
  resume_margin_in: 0.4           # 0.4–1 inch
  resume_pages: 1
  resume_include_base_skills: true # use curated resume_skill_groups, posting matches first
  resume_compact_spacing: true     # shorter section/list/entry gaps
  resume_compact_education: true
  resume_honors_inline: true       # honors after GPA in compact education
  resume_skills_natural_wrap: true # ordinary spaces rather than unbreakable names
```

Typography controls apply to the LaTeX resume, not the cover letter or Typst fallback. `resume_include_base_skills` is renderer-independent: it uses the configured group names and order, includes only supported strong/working skills, and moves direct posting matches to the front of each group without inventing new labels. With no posting, it keeps the group's base order. Always inspect the actual PDF for wraps and page count.
