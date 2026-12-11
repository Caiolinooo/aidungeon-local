-- Mesa com mestre: o que acontece quando o cronômetro da rodada zera
-- ('resolve' = resolve sozinha com as ações enviadas; 'wait' = espera o mestre)
-- e a pausa do cronômetro da rodada aberta.
ALTER TABLE coop_tables ADD COLUMN gm_timeout TEXT NOT NULL DEFAULT 'resolve';
ALTER TABLE coop_rounds ADD COLUMN timer_paused_at TEXT;
