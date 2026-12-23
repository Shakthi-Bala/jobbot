# daily-discovery

1. Poll all boards in `companies.yaml`, parse alert emails, and run targeted web searches.
2. Parse each new posting into the schema, and drop exclusions.
3. Deduplicate and verify each posting is active.
4. Run the fit agent on new jobs.
5. Write `data/daily_log.md`: new shortlist, expiring deadlines, and follow-ups due.
6. Tell the user what the run did not cover (its "Not covered by this run" lines): `browse:`
   job-site searches and alert-email links on Dice, LinkedIn, Indeed or Workday. If you
   have a browser, offer `job-board-search.md` and `workday-postings.md`; never fetch
   those sites with scripts.

Code: `agents/discover.py:run` (1-3), `agents/fit.py:run` (4), `agents/tracker.py:daily_log` (5), `agents/browse.py:reminder` (6).
