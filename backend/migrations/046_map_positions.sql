CREATE TABLE IF NOT EXISTS map_positions(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  card_id TEXT NOT NULL REFERENCES story_cards(id) ON DELETE CASCADE,
  x REAL NOT NULL,
  y REAL NOT NULL,
  created_at TEXT,
  PRIMARY KEY(adventure_id, card_id)
);
