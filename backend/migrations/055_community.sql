-- 055: controles de publicação, descoberta, avaliações, trecho compartilhado,
-- perfis, avisos, preferências por usuário e mesa aberta. Tudo local: nada
-- aqui sai do servidor do operador.

ALTER TABLE publications ADD COLUMN status TEXT NOT NULL DEFAULT 'published';

ALTER TABLE publications ADD COLUMN visibility TEXT NOT NULL DEFAULT 'public';

ALTER TABLE publications ADD COLUMN remixable INTEGER NOT NULL DEFAULT 1;

ALTER TABLE publications ADD COLUMN content_rating TEXT NOT NULL DEFAULT 'livre';

ALTER TABLE publications ADD COLUMN long_description TEXT NOT NULL DEFAULT '';

ALTER TABLE publications ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS publication_bookmarks(
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (publication_id, username)
);

CREATE TABLE IF NOT EXISTS publication_feedback(
  id TEXT PRIMARY KEY,
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
  comment TEXT NOT NULL DEFAULT '',
  version INTEGER,
  adventure_id TEXT,
  turn_seq INTEGER,
  reply TEXT NOT NULL DEFAULT '',
  reply_by TEXT NOT NULL DEFAULT '',
  replied_at TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_publication_feedback_pub
  ON publication_feedback(publication_id, created_at);

CREATE TABLE IF NOT EXISTS scene_shares(
  token TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  owner TEXT NOT NULL,
  from_seq INTEGER NOT NULL,
  to_seq INTEGER NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  is_public INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  revoked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_scene_shares_adventure
  ON scene_shares(adventure_id, created_at);

CREATE TABLE IF NOT EXISTS follows(
  follower TEXT NOT NULL,
  author TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (follower, author)
);

CREATE INDEX IF NOT EXISTS idx_follows_author ON follows(author);

CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  read_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_notifications_user
  ON notifications(user, read_at, id);

CREATE TABLE IF NOT EXISTS user_prefs(
  username TEXT PRIMARY KEY,
  prefs_json TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL
);

ALTER TABLE coop_tables ADD COLUMN open_table INTEGER NOT NULL DEFAULT 0;

ALTER TABLE coop_tables ADD COLUMN open_note TEXT NOT NULL DEFAULT '';
