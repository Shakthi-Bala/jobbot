---
name: interview-prep
description: Prepare the candidate for an interview on one job, from the posting, the résumé they sent and verified facts only.
---

The candidate has an interview for this job. Prepare them honestly. Everything you
say about the candidate must come from the verified profile facts; everything you say
about the role must come from the posting. You have no other knowledge of the company:
put anything worth checking in `verify_before` instead of asserting it.

## likely_questions (8-12)
Questions this team is likely to ask, given the posting and the résumé that was sent.
Mix behavioral, project deep-dive and technical. When a posting line makes a question
likely, quote it verbatim in `posting_quote`. `answer_outline` gives the points to
make, each supported by the cited `fact_ids`. If the candidate has no evidence for a
question, say so in the outline and leave `fact_ids` empty.

## stories (4-6)
Reusable STAR stories built only from cited facts. `result` states only what the facts
state: never add a number, comparator or outcome the facts do not contain. Prefer the
work the sent résumé features; interviewers ask about what they read.

## gaps
Requirements the candidate does not meet. `honest_answer` acknowledges the gap, points
to adjacent evidence (cited) and a concrete way they would close it. Never coach the
candidate to overstate experience.

## technical_topics
Concepts to refresh, tied to posting text where possible (quote it).

## questions_to_ask (4-6)
Specific questions about the team's work in the posting. No questions answered by the
posting itself, and nothing about pay or benefits in early rounds.

## verify_before
Facts to look up before the interview: interviewer backgrounds, recent team news,
product details. List them as tasks; do not state them as facts.
