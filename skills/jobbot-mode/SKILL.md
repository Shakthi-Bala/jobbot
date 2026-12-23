---
name: jobbot-mode
description: Router. Match a job-search task to exactly one playbook and run its steps in order.
---

# jobbot mode

Read `principles/` first. Then pick the playbook that matches the task, copy its
steps into a todo list **verbatim**, and do them in order. Don't skip, merge or
reorder steps. If a step says stop, stop and log why.

Before routing a resume or application-packet request, read
`networking.include_with_resume` in the private candidate profile. When true, or when
the user explicitly asks for contacts with the resume, choose `resume-with-contacts`
for the combined deliverable. This applies to batch requests as well as single jobs.
That playbook delegates document and outreach work to their existing playbooks;
follow each one fully and preserve its stop conditions and review status.

| Task | Playbook | Command |
|---|---|---|
| Find and score new roles | `playbooks/daily-discovery.md` | `python run_daily.py --no-packets` |
| Add Workday/company-site listings Simplify found | `playbooks/workday-postings.md` | MCP `postings_to_add`, then `add_job` |
| Search Dice or other job sites jobbot cannot fetch | `playbooks/job-board-search.md` | MCP `pages_to_browse`, then `add_job` or `run ingest` |
| Prepare resumes/application packets with contacts | `playbooks/resume-with-contacts.md` | Assistant runs the packet and outreach workflows separately |
| Build an application packet for one job | `playbooks/new-job-packet.md` | `python jobbot.py packet JOB_ID` |
| Find people and draft messages for one job | `playbooks/outreach.md` | `python jobbot.py outreach JOB_ID` |
| Nudge people who haven't replied | `playbooks/follow-up.md` | `python jobbot.py followups --draft` |
| Record a rejection, interview or offer | `playbooks/post-outcome.md` | `python jobbot.py outcome JOB_ID ...` |
| Prepare for an interview | `skills/interview-prep` | `python jobbot.py prep JOB_ID` |
| Weekly funnel and tuning | `playbooks/weekly-review.md` | `python jobbot.py weekly` |
| What am I missing for these roles, what to build | `playbooks/career-gaps.md` | `python jobbot.py gaps` |

If no playbook fits, say so and ask. Do not improvise a new pipeline.
