-- JSON de mundo do cenário (motor de mundo): tabelas e conteúdo que viram
-- sim_state.world e estado de jogo quando a aventura nasce.
ALTER TABLE scenarios ADD COLUMN world_config TEXT DEFAULT '{}';
