-- jobbot tracker schema. Safe to re-run: every statement is idempotent.

CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,               -- hash(company, norm_title, location)
  company TEXT, title TEXT, location TEXT, req_id TEXT,
  url TEXT, source TEXT,             -- greenhouse | lever | ashby | simplify | alert_email | web | manual | browse page name
  posted_at TEXT, deadline TEXT, first_seen TEXT, last_verified TEXT,
  active INTEGER DEFAULT 1,
  raw_text TEXT,                     -- stored posting (untrusted data)
  raw_html TEXT,                     -- retained for hidden-text injection checks
  parsed_json TEXT,                  -- must_have, nice_to_have, restrictions...
  status TEXT DEFAULT 'discovered',  -- pipeline status, see README section 9
  comp_min INTEGER, comp_max INTEGER,-- annual base pay in USD, from the posting
  comp_currency TEXT, comp_text TEXT, comp_source TEXT,  -- ats | text
  resume_family TEXT, resume_family_source TEXT          -- perception|rl|robotics_swe|ml; auto | manual
);

CREATE TABLE IF NOT EXISTS fit (
  job_id TEXT PRIMARY KEY REFERENCES jobs(id),
  score INTEGER, strengths_json TEXT, gaps_json TEXT,
  restrictions_json TEXT,            -- each with verbatim quote
  unknowns_json TEXT, questions_json TEXT,
  decision TEXT,                     -- shortlist | skip | blocked
  created_at TEXT
);

CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT, kind TEXT,            -- resume | cover_letter | answers | outreach
  path TEXT, sha256 TEXT, version INTEGER,
  review_status TEXT,                -- pending | changes_requested | needs_input | passed
  created_at TEXT, tagged_path TEXT   -- archived fact-tagged source for a resume, if available
);

CREATE TABLE IF NOT EXISTS contacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT, name TEXT, role TEXT, company TEXT,
  sources_json TEXT,                 -- >=2 URLs confirming identity
  reason TEXT, channel TEXT,
  status TEXT,                       -- drafted | sent | replied | referral | no_reply
  sent_at TEXT, next_followup TEXT,
  created_at TEXT,
  UNIQUE (company, name)
);

CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT, actor TEXT,           -- agent name or "me"
  action TEXT,                       -- applied | sent | replied | interview | rejected | offer
  detail TEXT, doc_id INTEGER, at TEXT
);

CREATE TABLE IF NOT EXISTS followups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT, contact_id INTEGER, due TEXT, note TEXT, done INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_docs_job ON documents(job_id);
CREATE INDEX IF NOT EXISTS idx_followups_due ON followups(due, done);
CREATE INDEX IF NOT EXISTS idx_applied_job ON actions(job_id) WHERE action='applied';
CREATE INDEX IF NOT EXISTS idx_manual_job ON actions(job_id, id) WHERE actor='me' AND action IN ('skip','unskip');

-- Enforce one new application per job without rewriting legacy duplicate history.
CREATE TRIGGER IF NOT EXISTS one_application_insert BEFORE INSERT ON actions
WHEN NEW.action='applied' AND EXISTS (SELECT 1 FROM actions WHERE job_id=NEW.job_id AND action='applied')
BEGIN SELECT RAISE(ABORT, 'application already recorded'); END;

CREATE TRIGGER IF NOT EXISTS one_application_move BEFORE UPDATE OF job_id, action ON actions
WHEN NEW.action='applied' AND (OLD.action IS NOT NEW.action OR OLD.job_id IS NOT NEW.job_id)
AND EXISTS (SELECT 1 FROM actions WHERE job_id=NEW.job_id AND action='applied')
BEGIN SELECT RAISE(ABORT, 'application already recorded'); END;
