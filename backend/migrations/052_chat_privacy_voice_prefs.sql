-- Conversa privada com NPC: cada linha guarda quem falou, para o histórico
-- mostrar a cada jogador só as próprias falas (o narrador continua lendo todas).
ALTER TABLE npc_memories ADD COLUMN username TEXT NOT NULL DEFAULT '';

-- Voz: velocidade e volume escolhidos por jogador.
CREATE TABLE IF NOT EXISTS user_voice_prefs (
  username TEXT PRIMARY KEY,
  voice_speed REAL NOT NULL DEFAULT 1.0,
  voice_volume REAL NOT NULL DEFAULT 1.0,
  updated_at TEXT NOT NULL
);
