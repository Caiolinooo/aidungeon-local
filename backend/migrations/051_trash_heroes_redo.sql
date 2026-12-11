-- Lixeira de aventuras: apagar marca a data; some das listas e do jogo e pode
-- voltar por 30 dias. Depois disso (ou em "Apagar de vez") a linha sai de fato.
ALTER TABLE adventures ADD COLUMN deleted_at TEXT;

CREATE INDEX IF NOT EXISTS idx_adventures_deleted ON adventures(deleted_at);

-- Heróis salvos da conta ("passaporte"): independentes de qualquer aventura.
-- O retrato é uma cópia própria em data/heroes; nível e itens só viajam
-- quando o anfitrião da nova aventura permite.
CREATE TABLE IF NOT EXISTS saved_heroes (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  name TEXT NOT NULL,
  background TEXT NOT NULL DEFAULT '',
  sheet TEXT NOT NULL DEFAULT '{}',
  portrait_prompt TEXT NOT NULL DEFAULT '',
  voice TEXT NOT NULL DEFAULT '',
  portrait_path TEXT NOT NULL DEFAULT '',
  portrait_media_type TEXT NOT NULL DEFAULT '',
  level INTEGER NOT NULL DEFAULT 1,
  items TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_saved_heroes_owner ON saved_heroes(owner, updated_at);

-- Refazer: o último turno desfeito, um por aventura. Vale só enquanto nada
-- mudou depois do desfazer.
CREATE TABLE IF NOT EXISTS redo_stash (
  adventure_id TEXT PRIMARY KEY REFERENCES adventures(id) ON DELETE CASCADE,
  payload TEXT NOT NULL,
  created_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
