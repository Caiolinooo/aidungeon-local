-- Um estúdio por jogador. Cada personagem do catálogo é um card desse estúdio.
CREATE UNIQUE INDEX IF NOT EXISTS idx_character_studio_owner
    ON adventures(owner) WHERE source='character_studio';

CREATE TABLE IF NOT EXISTS character_catalog (
    card_id TEXT PRIMARY KEY REFERENCES story_cards(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS character_catalog_instances (
    catalog_id TEXT NOT NULL REFERENCES character_catalog(card_id) ON DELETE CASCADE,
    adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL UNIQUE REFERENCES story_cards(id) ON DELETE CASCADE,
    PRIMARY KEY (catalog_id, adventure_id)
);

CREATE INDEX IF NOT EXISTS idx_jobs_catalog_prepare ON jobs(adventure_id,ref_id,created_at DESC)
    WHERE type='catalog_prepare';
