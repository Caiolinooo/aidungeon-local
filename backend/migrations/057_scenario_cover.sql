-- 057: capa do próprio cenário. Antes a capa só existia na publicação; um
-- pacote restaurado ou uma cópia não tinham de onde tirar a capa.
-- Guarda um caminho do servidor (/api/media/covers/<id>) ou uma URL http(s).

ALTER TABLE scenarios ADD COLUMN cover_image TEXT DEFAULT '';
