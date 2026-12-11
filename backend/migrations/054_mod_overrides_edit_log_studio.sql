-- Mods que alteram registros, ordem dos mods, desfazer de edições, notas do
-- autor, chaves de API de autor e histórico do assistente de mundo (WS7).
-- O mesmo DDL está em schema.sql: banco novo marca este número sem rodar.

-- Valor que um mod sobrescreveu ou removeu numa aventura. Desligar ou remover o
-- mod devolve `before_json`. Uma linha por alvo e por mod, na ordem em que entrou.
CREATE TABLE IF NOT EXISTS adventure_mod_overrides(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  mod_version_id TEXT NOT NULL,
  target_kind TEXT NOT NULL,
  target_id TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mod_overrides_adv ON adventure_mod_overrides(adventure_id, id);

ALTER TABLE adventure_mods ADD COLUMN position INTEGER NOT NULL DEFAULT 0;
ALTER TABLE adventure_mods ADD COLUMN previous_version_id TEXT;
ALTER TABLE mods ADD COLUMN deleted_at TEXT;

-- Edição feita pelos painéis do dono, para desfazer sem desfazer turnos.
CREATE TABLE IF NOT EXISTS edit_log(
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  actor TEXT NOT NULL DEFAULT '',
  target_kind TEXT NOT NULL,
  target_id TEXT NOT NULL DEFAULT '',
  label TEXT NOT NULL DEFAULT '',
  before_json TEXT,
  after_json TEXT,
  created_at TEXT NOT NULL,
  undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_edit_log_adv ON edit_log(adventure_id, created_at DESC);

-- Bloco de notas do autor: nunca exportado, publicado nem enviado ao narrador.
ALTER TABLE scenarios ADD COLUMN notes TEXT DEFAULT '';

-- Chaves de API para ferramentas de autor. Só o hash fica guardado.
CREATE TABLE IF NOT EXISTS api_keys(
  id TEXT PRIMARY KEY,
  user TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL DEFAULT '',
  prefix TEXT NOT NULL DEFAULT '',
  scope TEXT NOT NULL DEFAULT 'author',
  created_at TEXT NOT NULL,
  last_used_at TEXT,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_api_keys_user ON api_keys(user, created_at DESC);

-- Patch do assistente aplicado ao mundo de um cenário, com o JSON de antes.
CREATE TABLE IF NOT EXISTS world_assist_log(
  id TEXT PRIMARY KEY,
  scenario_id TEXT NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
  actor TEXT NOT NULL DEFAULT '',
  request TEXT NOT NULL DEFAULT '',
  summary_json TEXT NOT NULL DEFAULT '[]',
  before_json TEXT NOT NULL,
  after_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_world_assist_scenario ON world_assist_log(scenario_id, created_at DESC);
