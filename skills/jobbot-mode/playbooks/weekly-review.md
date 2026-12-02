# weekly-review

1. Run `python jobbot.py weekly` (writes `data/weekly_review.md`).
2. Report the funnel: discovered -> shortlisted -> applied -> responses.
3. Report reply and interview rates by source, pay band, résumé version and role type.
   Rows marked * have fewer than 5 applications; do not recommend changes from them.
4. Suggest threshold tuning only when there are at least 10 applications with outcomes.
5. Stop. You decide whether to change `targets.min_fit_score` or `companies.yaml`.
