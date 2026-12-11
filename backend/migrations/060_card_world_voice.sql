-- Voz do mundo escolhida para a ficha da aventura (world.voices[].id). A voz
-- do servidor continua em `voice`; por este id a fala sai na velocidade que o
-- autor declarou. Vazio: voz escolhida à mão.
ALTER TABLE story_cards ADD COLUMN world_voice_id TEXT DEFAULT '';
