-- App state. Football data lives in DuckDB (read-only); everything the app writes lives here.
CREATE TABLE IF NOT EXISTS specs (
  id INTEGER PRIMARY KEY,
  version INTEGER NOT NULL DEFAULT 1,
  json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS solutions (
  id INTEGER PRIMARY KEY,
  spec_id INTEGER NOT NULL REFERENCES specs(id),
  json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  trigger TEXT NOT NULL CHECK (trigger IN ('user','schedule','event')),
  spec_id INTEGER REFERENCES specs(id),
  model TEXT,
  input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  cache_read_tokens INTEGER DEFAULT 0,
  cache_write_tokens INTEGER DEFAULT 0,
  cost_usd REAL DEFAULT 0,
  latency_ms INTEGER,
  status TEXT NOT NULL DEFAULT 'running',
  data_version TEXT,
  error TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS tool_calls (
  id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES runs(id),
  tool TEXT NOT NULL,
  args_json TEXT NOT NULL,
  result_hash TEXT,
  row_count INTEGER,
  citation_json TEXT,
  duration_ms INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY,
  run_id INTEGER REFERENCES runs(id),
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  data_version TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','approved','rejected','stale','sent')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  decided_at TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY,
  proposal_id INTEGER NOT NULL REFERENCES proposals(id),
  action TEXT NOT NULL CHECK (action IN ('approve','edit','reject')),
  edit_json TEXT,
  reason TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS preferences (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  value_json TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS watches (
  id INTEGER PRIMARY KEY,
  spec_id INTEGER NOT NULL REFERENCES specs(id),
  last_solution_hash TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
-- A follow-up question on an Ask answer. Its work is an ordinary run (trigger 'user', no Spec of its own), so its
-- tool calls, tokens and cost land in runs/tool_calls like any run; this row links that run to the answer it
-- follows (parent_run_id) and keeps the question, the answer and the loop's own status. Added by CREATE TABLE IF
-- NOT EXISTS, so an existing state DB gains it on the next connect and no existing row changes.
CREATE TABLE IF NOT EXISTS followups (
  id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES runs(id),
  parent_run_id INTEGER NOT NULL REFERENCES runs(id),
  question TEXT NOT NULL,
  answer TEXT,
  status TEXT NOT NULL DEFAULT 'running'
    CHECK (status IN ('running','ok','refused','step_limit','error')),
  error TEXT,
  reader TEXT,
  steps_json TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS followups_parent ON followups(parent_run_id);
-- The daily spend cap's ledger (backend/agent/spend_cap.py). While TDA_DAILY_CAP_USD is set, every Claude API
-- request first reserves its worst case here (reserved_usd), checked against today's total under a lock, and is
-- settled with its priced usage once it returns or fails (actual_usd; NULL while in flight). Dated by when the
-- request was sent (`at`, UTC), not by the run it belongs to. Without a cap nothing is written. Added by CREATE
-- TABLE IF NOT EXISTS, so an existing state DB gains it on the next connect.
CREATE TABLE IF NOT EXISTS spend_ledger (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL DEFAULT (datetime('now')),
  kind TEXT NOT NULL,
  model TEXT,
  reserved_usd REAL NOT NULL,
  actual_usd REAL
);
CREATE INDEX IF NOT EXISTS spend_ledger_at ON spend_ledger(at);
