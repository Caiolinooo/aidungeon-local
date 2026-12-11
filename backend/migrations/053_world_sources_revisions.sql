-- Formato de mundo: documento de origem, revisões do rascunho e lixeira.
-- scenario_sources guarda o documento importado inteiro (exportar de volta
-- sobrepõe as edições nativas a ele). scenario_revisions é o histórico do
-- rascunho: uma linha por gravação com hash novo, só as 50 últimas.
CREATE TABLE IF NOT EXISTS scenario_sources (
  scenario_id TEXT PRIMARY KEY REFERENCES scenarios(id) ON DELETE CASCADE,
  format TEXT NOT NULL DEFAULT 'voyage-v38',
  engine_version TEXT NOT NULL DEFAULT '',
  document TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scenario_revisions (
  id TEXT PRIMARY KEY,
  scenario_id TEXT NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  content_hash TEXT NOT NULL,
  snapshot TEXT NOT NULL,
  author TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  restored_from TEXT,
  UNIQUE (scenario_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_scenario_revisions_head
  ON scenario_revisions(scenario_id, seq DESC);

ALTER TABLE scenarios ADD COLUMN deleted_at TEXT;
