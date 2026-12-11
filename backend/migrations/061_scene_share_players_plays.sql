-- 061: trecho compartilhado por quem joga na mesa (regra do dono) e partidas
-- de uma publicação gravadas no momento em que começam, para a contagem não
-- cair quando o save é apagado.

ALTER TABLE scene_shares ADD COLUMN created_by TEXT NOT NULL DEFAULT '';

UPDATE scene_shares SET created_by=owner WHERE created_by='';

ALTER TABLE coop_tables ADD COLUMN scene_share_players TEXT NOT NULL DEFAULT 'accounts';

CREATE TABLE IF NOT EXISTS publication_plays(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  adventure_id TEXT NOT NULL UNIQUE,
  username TEXT NOT NULL DEFAULT '',
  version INTEGER,
  turns INTEGER NOT NULL DEFAULT 0,
  completed INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_publication_plays_pub
  ON publication_plays(publication_id, username);

INSERT OR IGNORE INTO publication_plays(publication_id, adventure_id, username, version, started_at)
SELECT a.publication_id, a.id, COALESCE(a.owner, ''), a.publication_version, COALESCE(a.created_at, '')
FROM adventures a JOIN publications p ON p.id=a.publication_id
WHERE COALESCE(a.source, '') != 'playtest';
