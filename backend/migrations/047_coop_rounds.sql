-- Mesa cooperativa: rodada simultânea com uma só resolução narrativa.
-- Chat da mesa e convites locais ficam fora de world_events e do prompt.
CREATE TABLE IF NOT EXISTS coop_tables (
  adventure_id TEXT PRIMARY KEY REFERENCES adventures(id) ON DELETE CASCADE,
  enabled INTEGER NOT NULL DEFAULT 0,
  absence_policy TEXT NOT NULL DEFAULT 'wait',
  updated_at TEXT NOT NULL,
  updated_by TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS coop_rounds (
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  number INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  gm_note TEXT NOT NULL DEFAULT '',
  resolver TEXT NOT NULL DEFAULT '',
  before_seq INTEGER,
  combined_text TEXT NOT NULL DEFAULT '',
  action_id INTEGER REFERENCES actions(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  started_at TEXT,
  resolved_at TEXT,
  UNIQUE (adventure_id, number)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_coop_rounds_live
  ON coop_rounds(adventure_id) WHERE status != 'resolved';

CREATE TABLE IF NOT EXISTS coop_intents (
  round_id TEXT NOT NULL REFERENCES coop_rounds(id) ON DELETE CASCADE,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  client_id TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL,
  text TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ready',
  gm_reply TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (round_id, username)
);

CREATE INDEX IF NOT EXISTS idx_coop_intents_client
  ON coop_intents(adventure_id, username, client_id);

CREATE TABLE IF NOT EXISTS coop_chat (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  client_id TEXT NOT NULL,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (adventure_id, username, client_id)
);

CREATE TABLE IF NOT EXISTS coop_invites (
  code TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked_at TEXT
);
