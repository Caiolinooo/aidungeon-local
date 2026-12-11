-- Mídia (WS9): versões da arte de cena, galeria pessoal, imagens de mundo
-- fora de aventura, fila própria de mídia e trilha guardada no servidor.

-- Arte escolhida para uma cena. Sem linha, vale a imagem mais recente.
CREATE TABLE IF NOT EXISTS scene_art_current(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  scene_ref TEXT NOT NULL,
  image_id TEXT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
  previous_image_id TEXT DEFAULT '',
  updated_at TEXT,
  PRIMARY KEY(adventure_id, scene_ref)
);

-- Favoritas (collection '') e coleções com nome, por jogador.
CREATE TABLE IF NOT EXISTS image_favorites(
  username TEXT NOT NULL,
  image_id TEXT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
  collection TEXT NOT NULL DEFAULT '',
  created_at TEXT,
  PRIMARY KEY(username, image_id, collection)
);

-- Quem enviou o arquivo. Vazio: imagem gerada pelo jogo.
ALTER TABLE images ADD COLUMN uploaded_by TEXT DEFAULT '';

-- Imagens que não pertencem a uma aventura: arte das fichas de um mundo
-- (scope 'scenario') e capas de publicação (scope 'cover').
CREATE TABLE IF NOT EXISTS media_images(
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL DEFAULT '',
  scope TEXT NOT NULL DEFAULT 'scenario',
  scenario_id TEXT REFERENCES scenarios(id) ON DELETE CASCADE,
  kind TEXT NOT NULL DEFAULT 'portrait',
  title TEXT DEFAULT '',
  prompt TEXT DEFAULT '',
  file_path TEXT NOT NULL,
  provider TEXT DEFAULT '',
  width INTEGER,
  height INTEGER,
  media_type TEXT DEFAULT 'image/png',
  created_at TEXT
);

-- Fila de mídia de mundo (card_image) e de música gerada (music). A tabela
-- jobs exige uma aventura; estes pedidos nascem antes dela.
CREATE TABLE IF NOT EXISTS media_jobs(
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL DEFAULT '',
  scenario_id TEXT REFERENCES scenarios(id) ON DELETE CASCADE,
  adventure_id TEXT REFERENCES adventures(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  ref TEXT DEFAULT '',
  payload TEXT DEFAULT '{}',
  result TEXT,
  error TEXT,
  created_at TEXT,
  started_at TEXT,
  finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_media_jobs_queue ON media_jobs(status, created_at);

-- Faixas da trilha, por mundo (scenario_id) ou por campanha (adventure_id).
-- `use`: exploracao | combate | cidade | tensao | criacao | local:<nome> | ''.
CREATE TABLE IF NOT EXISTS soundtrack_tracks(
  id TEXT PRIMARY KEY,
  scenario_id TEXT REFERENCES scenarios(id) ON DELETE CASCADE,
  adventure_id TEXT REFERENCES adventures(id) ON DELETE CASCADE,
  owner TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  use TEXT NOT NULL DEFAULT '',
  file_path TEXT NOT NULL,
  mime TEXT NOT NULL DEFAULT 'audio/mpeg',
  duration REAL,
  size INTEGER,
  source TEXT NOT NULL DEFAULT 'upload',
  created_at TEXT
);
