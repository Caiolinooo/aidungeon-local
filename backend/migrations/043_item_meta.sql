-- Nível e arte dos itens do inventário, por aventura. Fica fora do sim_state
-- porque é escrito em segundo plano, enquanto o turno regrava o estado.
CREATE TABLE IF NOT EXISTS item_meta(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  item_key TEXT NOT NULL,
  name TEXT NOT NULL,
  tier TEXT DEFAULT '',
  image_id TEXT DEFAULT '',
  updated_at TEXT,
  PRIMARY KEY(adventure_id, item_key)
);
