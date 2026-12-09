-- Os catálogos antigos já distinguiam uma pessoa real de uma figura pública.
-- Conserva essa escolha também nas participações que ainda não têm tipo.
UPDATE story_cards
SET sheet = json_set(sheet, '$.catalog_identity_kind', 'private')
WHERE id IN (
    SELECT i.card_id
    FROM character_catalog_instances i
    JOIN story_cards c ON c.id = i.catalog_id
    WHERE json_valid(c.sheet) AND json_extract(c.sheet, '$.real_person') = 1
      AND json_extract(c.sheet, '$.catalog_public_figure') = 0
      AND json_extract(c.sheet, '$.catalog_identity_kind') IS NULL
) AND json_valid(sheet) AND json_extract(sheet, '$.catalog_identity_kind') IS NULL;

UPDATE story_cards
SET sheet = json_set(sheet, '$.catalog_identity_kind', 'private')
WHERE id IN (SELECT card_id FROM character_catalog)
  AND json_valid(sheet) AND json_extract(sheet, '$.real_person') = 1
  AND json_extract(sheet, '$.catalog_public_figure') = 0
  AND json_extract(sheet, '$.catalog_identity_kind') IS NULL;
