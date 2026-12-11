-- Mesa compartilhada: lugares, cronômetro da rodada, vez pulada, PvP,
-- falas de NPC do mestre e chat com edição, sussurro e resposta.
ALTER TABLE coop_tables ADD COLUMN max_seats INTEGER NOT NULL DEFAULT 5;
ALTER TABLE coop_tables ADD COLUMN round_timer_s INTEGER NOT NULL DEFAULT 0;
ALTER TABLE coop_tables ADD COLUMN turn_timeout_s INTEGER NOT NULL DEFAULT 0;
ALTER TABLE coop_tables ADD COLUMN pvp INTEGER NOT NULL DEFAULT 0;
ALTER TABLE coop_tables ADD COLUMN turn_seen_user TEXT NOT NULL DEFAULT '';
ALTER TABLE coop_tables ADD COLUMN turn_since TEXT;
ALTER TABLE coop_tables ADD COLUMN chat_rev INTEGER NOT NULL DEFAULT 0;
ALTER TABLE coop_rounds ADD COLUMN timer_started_at TEXT;
ALTER TABLE coop_rounds ADD COLUMN npc_lines TEXT NOT NULL DEFAULT '[]';
ALTER TABLE coop_chat ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat';
ALTER TABLE coop_chat ADD COLUMN to_user TEXT NOT NULL DEFAULT '';
ALTER TABLE coop_chat ADD COLUMN reply_to INTEGER;
ALTER TABLE coop_chat ADD COLUMN edited_at TEXT;
ALTER TABLE coop_chat ADD COLUMN deleted_at TEXT;
