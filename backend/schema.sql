-- AI Dungeon Local — schema do banco (SQLite, aidungeon.db)
-- Fonte: PLANO.md §4.1 (NÃO alterar campos sem atualizar o plano)

CREATE TABLE scenarios(
  id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT DEFAULT '',
  ai_instructions TEXT DEFAULT '', plot_essentials TEXT DEFAULT '',
  authors_note TEXT DEFAULT '', opening_text TEXT DEFAULT '',
  image_style TEXT DEFAULT '',
  tags TEXT DEFAULT '[]', third_person INTEGER DEFAULT 0,
  story_cards TEXT DEFAULT '[]',       -- v2: cards do rascunho do assistente (JSON)
  story_starts TEXT DEFAULT '[]',      -- inícios nomeados [{id,title,text}]; o primeiro é o padrão
  owner TEXT DEFAULT '',
  created_at TEXT, updated_at TEXT);

CREATE TABLE adventures(
  id TEXT PRIMARY KEY, scenario_id TEXT REFERENCES scenarios(id),
  title TEXT NOT NULL, description TEXT DEFAULT '',
  ai_instructions TEXT DEFAULT '', plot_essentials TEXT DEFAULT '',
  authors_note TEXT DEFAULT '', story_summary TEXT DEFAULT '',
  tags TEXT DEFAULT '[]', third_person INTEGER DEFAULT 0,
  source TEXT DEFAULT 'new',            -- 'new' | 'import' | 'character_studio'
  ui_profile TEXT DEFAULT '',           -- v0.7.0: manifesto JSON de controles (IA)
  ui_state TEXT DEFAULT '',             -- v0.7.0: estado JSON dos widgets
  created_at TEXT, updated_at TEXT);

CREATE TABLE actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  adventure_id TEXT NOT NULL REFERENCES adventures(id),
  seq INTEGER NOT NULL,                  -- ordem absoluta (não o id do backup!)
  type TEXT NOT NULL CHECK(type IN ('start','continue','do','say','story','see')),
  text TEXT NOT NULL, created_at TEXT, edited_at TEXT,
  UNIQUE(adventure_id, seq));

CREATE TABLE story_cards(
  id TEXT PRIMARY KEY, adventure_id TEXT NOT NULL REFERENCES adventures(id),
  title TEXT DEFAULT '', type TEXT DEFAULT 'other',
  triggers TEXT DEFAULT '[]',            -- JSON array de palavras-chave
  entry TEXT DEFAULT '', pinned INTEGER DEFAULT 0,
  use_for_character_creation INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT);

CREATE TABLE memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  adventure_id TEXT NOT NULL REFERENCES adventures(id),
  text TEXT NOT NULL, seq_start INTEGER, seq_end INTEGER,
  embedding BLOB,                        -- fase 4 (pode ser NULL)
  embedding_model TEXT,                  -- fase 4: nome do modelo (ex.: Qwen3-Embedding-0.6B)
  embedding_dim INTEGER,                 -- fase 4: dimensão do vetor (ex.: 1024)
  created_at TEXT);

CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);

-- v2 (2026-10-08): imagens geradas pela ação "See"
CREATE TABLE images(
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id),
  action_seq INTEGER NOT NULL,
  prompt TEXT DEFAULT '',
  negative_prompt TEXT DEFAULT '',
  file_path TEXT NOT NULL,
  provider TEXT DEFAULT '',
  width INTEGER,
  height INTEGER,
  created_at TEXT);

-- v2: estilo visual da aventura (vem de state.imageStyle no backup)
ALTER TABLE adventures ADD COLUMN image_style TEXT DEFAULT '';

-- v0.3.0 (2026-10-08): assets por NPC nos story cards
ALTER TABLE story_cards ADD COLUMN portrait_image_id TEXT;
ALTER TABLE story_cards ADD COLUMN portrait_prompt TEXT DEFAULT '';
ALTER TABLE story_cards ADD COLUMN voice TEXT DEFAULT '';
ALTER TABLE story_cards ADD COLUMN vrm_id TEXT DEFAULT '';

-- v0.5.0 (2026-10-09): ficha estruturada do NPC (JSON: appearance, body,
-- clothing, personality, stats, notes) — alimenta retratos e a aba NPCs
ALTER TABLE story_cards ADD COLUMN sheet TEXT DEFAULT '';

-- Retrato de identidade: a primeira foto do NPC. Gerações seguintes (img2img)
-- partem deste arquivo; geração automática não substitui portrait_image_id.
ALTER TABLE story_cards ADD COLUMN portrait_anchor_id TEXT;

-- v0.3.0: kind='portrait' + ref_id=card_id para retratos (action_seq=-1: retrato
-- não pertence ao feed de ações)
ALTER TABLE images ADD COLUMN kind TEXT DEFAULT 'scene';
ALTER TABLE images ADD COLUMN ref_id TEXT DEFAULT '';

-- Cache por conteúdo: a mesma cena/retrato reusa o arquivo em vez de regerar.
ALTER TABLE images ADD COLUMN cache_key TEXT DEFAULT '';
ALTER TABLE images ADD COLUMN reused_from TEXT DEFAULT '';

-- Clipe MP4 (migration 039). Raster antigo continua image/png, sem duração.
ALTER TABLE images ADD COLUMN media_type TEXT DEFAULT 'image/png';
ALTER TABLE images ADD COLUMN duration_ms INTEGER;
ALTER TABLE images ADD COLUMN source_image_id TEXT DEFAULT '';

-- v0.3.0: fila do pipeline assíncrono de assets (worker em app/jobs.py)
CREATE TABLE jobs(
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id),
  type TEXT NOT NULL,                -- 'character_portrait'
  status TEXT NOT NULL DEFAULT 'pending',  -- pending|running|done|error|canceled
  ref_id TEXT DEFAULT '',            -- story_card alvo
  payload TEXT DEFAULT '{}',         -- JSON de entrada
  result TEXT,                       -- JSON de saída (ex.: {"image": {...}})
  error TEXT,
  created_at TEXT, started_at TEXT, finished_at TEXT);

-- Donos: Caio é o admin. Cada aventura pertence a um usuário.
CREATE TABLE users(
  username TEXT PRIMARY KEY,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user',
  created_at TEXT);
ALTER TABLE adventures ADD COLUMN owner TEXT DEFAULT '';

-- --- Grok (G5): jobs com prioridade e chave de substituição (C5, migration 021)
ALTER TABLE jobs ADD COLUMN priority INTEGER DEFAULT 2;
ALTER TABLE jobs ADD COLUMN supersede_key TEXT DEFAULT '';
ALTER TABLE jobs ADD COLUMN source_revision INTEGER NOT NULL DEFAULT 0;
CREATE INDEX jobs_queue ON jobs(status, priority, created_at);

-- Compartilhar aventura e turno (migration 022). Banco novo não roda o
-- arquivo de migration: o init marca os números depois deste script.
CREATE TABLE adventure_shares(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  username TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
  created_at TEXT,
  PRIMARY KEY (adventure_id, username));
ALTER TABLE adventures ADD COLUMN turn_mode INTEGER DEFAULT 0;
ALTER TABLE adventures ADD COLUMN turn_user TEXT DEFAULT '';

-- Multiplayer ao vivo (migration 023): ator da ação, personagem do jogador
-- e regras de criação herdadas pela aventura.
ALTER TABLE actions ADD COLUMN actor TEXT DEFAULT '';
ALTER TABLE story_cards ADD COLUMN player_username TEXT DEFAULT '';
ALTER TABLE adventures ADD COLUMN character_rules TEXT DEFAULT '';

-- Life-sim (migration 024): memórias do NPC e o dia da aventura.
CREATE TABLE IF NOT EXISTS npc_memories (
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL,
  card_id TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'event',
  text TEXT NOT NULL,
  mood TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_npc_memories_card ON npc_memories(adventure_id, card_id, created_at);
ALTER TABLE adventures ADD COLUMN life_day INTEGER NOT NULL DEFAULT 0;
ALTER TABLE adventures ADD COLUMN life_tick_seq INTEGER NOT NULL DEFAULT 0;

-- Rulesets de personagem (migration 025).
-- Banco novo não roda o arquivo de migration: o mesmo DDL e os builtins ficam aqui.
-- O runner de migrations parte no ';', então o texto das regras não pode conter ponto e vírgula.

CREATE TABLE IF NOT EXISTS rulesets(
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  description TEXT DEFAULT '',
  rules TEXT NOT NULL,
  builtin INTEGER DEFAULT 0,
  created_at TEXT,
  updated_at TEXT);

INSERT OR IGNORE INTO rulesets(id, name, description, rules, builtin, created_at, updated_at) VALUES(
  'dnd-5e',
  'D&D 5e',
  'Fantasia heroica com classes, níveis e o d20.',
  'Criação de personagem. Atributos: Força, Destreza, Constituição, Inteligência, Sabedoria e Carisma. Role 4d6 descartando o menor, ou use o array 15, 14, 13, 12, 10 e 8. Escolha ancestralidade, classe e antecedente. Pontos de vida no nível 1: máximo do dado de vida mais Constituição. Proficiência inicial +2. Perícia treinada soma atributo e proficiência. Classe de Armadura depende de armadura, escudo e Destreza.

Testes. Role 1d20 mais o modificador contra a Classe de Dificuldade. Igual ou maior é sucesso. Em ataques, 1 natural falha e 20 natural é crítico com dados de dano em dobro. Vantagem fica com o maior de dois d20. Desvantagem fica com o menor.

Combate. Iniciativa é 1d20 mais Destreza. No turno: deslocamento, uma ação e às vezes ação bônus. O ataque acerta contra a Classe de Armadura. O dano é o dado da arma mais o modificador. A zero pontos de vida o personagem cai.

Magia. Espaços de magia voltam no descanso longo. A CD de resistência é 8 mais proficiência mais o atributo de conjuração. Concentração sob dano exige Constituição, CD 10 ou metade do dano. Truques não gastam espaço.

Morte. A zero pontos de vida, role 1d20 a cada turno. Dez ou mais é sucesso. Três sucessos estabilizam. Três falhas matam. Um 20 natural recupera 1 ponto de vida. Dano massivo igual ao máximo de pontos de vida mata na hora.',
  1,
  '2026-10-20T00:00:00.000Z',
  '2026-10-20T00:00:00.000Z');

INSERT OR IGNORE INTO rulesets(id, name, description, rules, builtin, created_at, updated_at) VALUES(
  'tormenta20',
  'Tormenta20',
  'Fantasia medieval com mana, perícias e o d20.',
  'Criação de personagem. Seis atributos: Força, Destreza, Constituição, Inteligência, Sabedoria e Carisma. Distribua pontos ou role 4d6 descartando o menor. Escolha raça, classe e origem. Pontos de vida iniciais vêm da classe mais Constituição. Pontos de mana vêm da classe mais o atributo de conjuração. Perícias treinam com pontos do nível 1 e sobem conforme o nível. Defesa é 10 mais Destreza e armadura, limitada pela carga.

Testes. Role 1d20 mais o bônus da perícia ou do atributo contra a CD. Igual ou maior é sucesso. Um 1 natural falha e um 20 natural é crítico, com efeito dobrado quando o narrador confirmar o acerto.

Combate. Iniciativa é 1d20 mais Destreza. No turno o personagem se move e faz uma ação padrão, e pode ter ação de movimento extra e reação. Ataque contra a Defesa do alvo. Dano soma o dado da arma ao modificador. Condições como sangrando e desprevenido alteram a cena.

Magia. Magias gastam pontos de mana. A CD de resistência é 10 mais metade do nível mais o modificador de conjuração. Magias sustentadas exigem concentração e caem se o conjurador ficar inconsciente. Truques e magias simples gastam pouco mana.

Morte. A zero pontos de vida o personagem fica morrendo e faz um teste de Constituição por turno. Três falhas matam. Dano que leve os pontos de vida a um valor negativo igual ao máximo mata na hora. Cura antes da morte estabiliza e tira o personagem de morrendo.',
  1,
  '2026-10-20T00:00:00.000Z',
  '2026-10-20T00:00:00.000Z');

INSERT OR IGNORE INTO rulesets(id, name, description, rules, builtin, created_at, updated_at) VALUES(
  'gurps',
  'GURPS',
  'Sistema genérico universal por pontos e 3d6.',
  'Criação de personagem. Quatro atributos: Força (ST), Destreza (DX), Inteligência (IQ) e Saúde (HT), cada um começando em 10. A campanha dá um orçamento de pontos, em geral 100 a 250. Atributos, vantagens, desvantagens e perícias custam ou devolvem pontos. Perícias têm nível baseado no atributo e no investimento. Escolha um conceito e compre o que a história precisa, sem ultrapassar o limite da mesa.

Testes. Role 3d6 e compare com o nível da perícia ou do atributo. Igual ou menor é sucesso. A margem é a diferença entre o nível e o resultado. Falha crítica ocorre com 18, ou 17 quando o nível é baixo. Sucesso crítico ocorre com 3 ou 4.

Combate. A ordem alterna por manobra. Cada turno escolhe uma manobra como ataque, defesa total ou movimento. Ataque é um teste da perícia de arma. Defesa é esquiva, bloqueio ou aparo. O dano depende da Força e da arma. A resistência a dano (RD) da armadura reduz o dano antes dos pontos de vida.

Magia. Magias são perícias de colégio. Lançar gasta fadiga conforme o custo da magia e exige um teste da perícia. Manter uma magia custa fadiga por minuto. Falha crítica em magia pode produzir um efeito adverso definido pelo narrador.

Morte. A zero pontos de vida o personagem cai e faz testes de Saúde para não morrer. Em pontos de vida negativos iguais ao máximo, a morte é quase certa sem ajuda imediata. Em menos cinco vezes os pontos de vida máximos a morte é instantânea. Cura e Primeiros Socorros estabilizam.',
  1,
  '2026-10-20T00:00:00.000Z',
  '2026-10-20T00:00:00.000Z');

INSERT OR IGNORE INTO rulesets(id, name, description, rules, builtin, created_at, updated_at) VALUES(
  'coc-7e',
  'Call of Cthulhu 7e',
  'Horror investigativo com perícias percentuais e Sanidade.',
  'Criação de personagem. Oito características: Força, Constituição, Tamanho, Destreza, Aparência, Inteligência, Poder e Educação. Role os dados indicados na ficha ou use um array da mesa. Escolha ocupação. Os pontos de perícia da ocupação saem de Educação, e os de interesse pessoal saem de Inteligência. Pontos de vida são a média de Constituição e Tamanho. Sanidade inicial é igual ao Poder. Pontos de magia são um quinto do Poder.

Testes. Role 1d100 e compare com a perícia. Igual ou menor é sucesso. Metade do valor é sucesso difícil. Um quinto é sucesso extremo. 01 é crítico. Falha acima da perícia, e 96 ou mais pode ser desastre quando a perícia é baixa. Teste oposto compara o nível de sucesso.

Combate. A iniciativa segue Destreza. No turno o investigador ataca, esquiva ou faz outra ação. Ataque de luta ou arma de fogo é um teste da perícia. Dano é o dado da arma mais o bônus de dano do corpo. Uma ferida grave ocorre quando um golpe tira metade ou mais dos pontos de vida cheios.

Magia. Grimórios e feitiços gastam pontos de magia e muitas vezes Sanidade. Ler um tomo pede teste e tempo. Lançar um feitiço é um teste de Poder ou da perícia indicada. O custo sai dos pontos de magia, que voltam com o descanso.

Morte e loucura. A zero pontos de vida o investigador está morrendo e morre se não for socorrido. Sanidade zero é loucura indefinida. Um choque que tire 5 ou mais de Sanidade pede um teste de insanidade. Falhar causa uma loucura temporária que o narrador descreve.',
  1,
  '2026-10-20T00:00:00.000Z',
  '2026-10-20T00:00:00.000Z');

INSERT OR IGNORE INTO rulesets(id, name, description, rules, builtin, created_at, updated_at) VALUES(
  'fate-core',
  'FATE Core',
  'Narrativa movida por aspectos, dados de fada e estresse.',
  'Criação de personagem. Defina um conceito, um problema e aspectos que descrevem quem a pessoa é. Escolha abordagens ou perícias numa pirâmide, do melhor para o mediano. Compre proezas que mudam uma regra a seu favor. O estresse tem caixas físicas e mentais. Consequências leve, moderada e grave absorvem dano maior e ficam na ficha até serem tratadas. O jogador escreve aspectos que possam ser invocados e compelidos.

Testes. Role quatro dados de fada, some o resultado de menos 4 a mais 4 e acrescente a perícia. Compare com a oposição, ativa ou passiva. Empate favorece quem resiste, ou gera um sucesso com custo. Sucesso faz o que queria. Sucesso com estilo, três ou mais acima, gera um fato extra ou um impulso.

Combate e conflito. Cada troca os personagens agem em ordem de iniciativa. As ações são superar, criar vantagem, atacar e defender. Ataque bem sucedido causa estresse igual à diferença. Estresse cheio empurra o dano para uma consequência. Sem caixa livre o personagem está fora de cena.

Magia. Trate magia como perícia, proeza ou extra da mesa. O custo aparece como aspecto, pontos de destino ou uma consequência. Invocar um aspecto de magia gasta um ponto de destino ou uma invocação gratuita criada antes.

Derrota. Não há morte automática. Fora de cena significa capturado, fugido ou incapacitado, conforme a história. Concessão antes da rolagem final evita o pior resultado e rende pontos de destino. Morte só ocorre se a mesa aceitar e o aspecto de consequência justificar.',
  1,
  '2026-10-20T00:00:00.000Z',
  '2026-10-20T00:00:00.000Z');

INSERT OR IGNORE INTO rulesets(id, name, description, rules, builtin, created_at, updated_at) VALUES(
  'savage-worlds',
  'Savage Worlds',
  'Ação cinematográfica com dados de traço, vantagens e complicações.',
  'Criação de personagem. Atributos e perícias usam dados de d4 a d12. O herói começa com Agilidade, Astúcia, Espírito, Força e Vigor em d4 e sobe gastando pontos. Perícias custam um ponto até o atributo e dois acima dele. Escolha vantagens e complicações. Complicações devolvem pontos para mais vantagens. Pontos de vida não existem: o dano vira condições. O dado curinga é rolado junto com o dado de traço e vale o maior.

Testes. Role o dado do traço e o dado curinga. O maior resultado conta. 4 ou mais é sucesso. Cada 4 acima disso é um aumento. 1 no dado de traço e no curinga é falha crítica. Bônus e penalidades somam ou subtraem do resultado, e o narrador pode pedir um teste oposto.

Combate. Iniciativa é uma carta de baralho, e o ás age antes. No turno o personagem se move e faz uma ação. Ataque é um teste de luta ou tiro contra 4, com penalidade se o alvo se defende. Dano que iguala ou supera a resistência deixa o alvo abalado. Dano maior causa ferimentos. Três ferimentos incapacitam.

Poderes. Poderes gastam pontos de poder e pedem um teste da perícia de foco, como conjuração ou fé. Falha gasta um ponto. Sucesso aplica o efeito. Um abalado pode interromper a manutenção de um poder contínuo.

Morte. Incapacitado pede um teste de Vigor. Falha deixa o herói sangrando e fora da cena. Sucesso deixa abalado e vulnerável. Complicação ou segundo golpe enquanto sangra pode matar, se a mesa quiser consequência permanente. Cura estabiliza e remove a condição de sangrando.',
  1,
  '2026-10-20T00:00:00.000Z',
  '2026-10-20T00:00:00.000Z');

-- Motor de regras e Modo Vida (migration 026).
ALTER TABLE adventures ADD COLUMN sim_state TEXT NOT NULL DEFAULT '{}';
ALTER TABLE actions ADD COLUMN rules_json TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS cloned_voices (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  ref_text TEXT NOT NULL,
  rvq BLOB NOT NULL,
  sample_seconds REAL NOT NULL DEFAULT 0,
  owner TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_cloned_voices_owner_name
  ON cloned_voices(owner, name COLLATE NOCASE);

-- Log durável do mundo e revisões (migration 030).
CREATE TABLE world_events (
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  event_id INTEGER NOT NULL,
  state_revision INTEGER NOT NULL,
  type TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  actor TEXT NOT NULL DEFAULT '',
  entity_id TEXT NOT NULL DEFAULT '',
  turn_seq INTEGER,
  generation_id TEXT NOT NULL DEFAULT '',
  correlation_id TEXT NOT NULL DEFAULT '',
  causation_id INTEGER,
  sim_day INTEGER,
  sim_minute INTEGER,
  created_at TEXT NOT NULL,
  idempotency_key TEXT,
  PRIMARY KEY (adventure_id, event_id),
  UNIQUE (adventure_id, idempotency_key)
);
CREATE INDEX idx_world_events_replay
  ON world_events(adventure_id, event_id);
CREATE INDEX idx_world_events_causation
  ON world_events(adventure_id, causation_id);

CREATE TABLE world_event_counters (
  adventure_id TEXT PRIMARY KEY REFERENCES adventures(id) ON DELETE CASCADE,
  last_event_id INTEGER NOT NULL DEFAULT 0,
  state_revision INTEGER NOT NULL DEFAULT 0
);

-- Tempo autônomo, leases e deduplicação de ticks (migration 031).
CREATE TABLE sim_runtime(
  adventure_id TEXT PRIMARY KEY REFERENCES adventures(id) ON DELETE CASCADE,
  running INTEGER NOT NULL DEFAULT 0,
  speed INTEGER NOT NULL DEFAULT 1 CHECK(speed IN (1, 4, 20)),
  tick_seq INTEGER NOT NULL DEFAULT 0,
  active_tick_id TEXT NOT NULL DEFAULT '',
  lease_owner TEXT NOT NULL DEFAULT '',
  lease_until REAL NOT NULL DEFAULT 0,
  last_tick_real REAL NOT NULL DEFAULT 0,
  updated_at TEXT
);
CREATE TABLE sim_ticks(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  tick_id TEXT NOT NULL,
  day INTEGER NOT NULL,
  minute INTEGER NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT,
  PRIMARY KEY(adventure_id, tick_id)
);

-- Foto lógica do turno (migration 032). Banco novo não roda o arquivo.
CREATE TABLE IF NOT EXISTS turn_canon (
  adventure_id TEXT NOT NULL,
  generation_id TEXT NOT NULL,
  anchor_action_id INTEGER,
  snapshot_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (adventure_id, generation_id)
);
CREATE INDEX IF NOT EXISTS idx_turn_canon_anchor
  ON turn_canon(adventure_id, anchor_action_id);

-- Mapa vivo, journal cruzado e imagens de locais (migration 034).
CREATE TABLE IF NOT EXISTS location_links(
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  from_card_id TEXT NOT NULL REFERENCES story_cards(id) ON DELETE CASCADE,
  to_card_id TEXT NOT NULL REFERENCES story_cards(id) ON DELETE CASCADE,
  travel_text TEXT DEFAULT '',
  travel_cost TEXT DEFAULT '',
  bidirectional INTEGER DEFAULT 1,
  discovered INTEGER DEFAULT 1,
  created_at TEXT,
  UNIQUE(adventure_id, from_card_id, to_card_id)
);
CREATE INDEX IF NOT EXISTS idx_location_links_adventure
  ON location_links(adventure_id, discovered);

CREATE TABLE IF NOT EXISTS map_positions(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  card_id TEXT NOT NULL REFERENCES story_cards(id) ON DELETE CASCADE,
  x REAL NOT NULL,
  y REAL NOT NULL,
  created_at TEXT,
  PRIMARY KEY(adventure_id, card_id)
);

CREATE TABLE IF NOT EXISTS map_state(
  adventure_id TEXT PRIMARY KEY REFERENCES adventures(id) ON DELETE CASCADE,
  current_card_id TEXT REFERENCES story_cards(id) ON DELETE SET NULL,
  arrival_after_seq INTEGER,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS journal_entries(
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  action_id INTEGER REFERENCES actions(id) ON DELETE SET NULL,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  entity_type TEXT DEFAULT '',
  entity_id TEXT DEFAULT '',
  related_json TEXT DEFAULT '[]',
  visibility TEXT DEFAULT 'public',
  created_at TEXT,
  UNIQUE(adventure_id, action_id, kind, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_journal_adventure
  ON journal_entries(adventure_id, created_at DESC);

CREATE TABLE IF NOT EXISTS location_images(
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  card_id TEXT NOT NULL REFERENCES story_cards(id) ON DELETE CASCADE,
  image_id TEXT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
  state_key TEXT DEFAULT '',
  created_at TEXT,
  UNIQUE(adventure_id, card_id, state_key)
);

-- Nível e arte dos itens do inventário (migration 043).
CREATE TABLE IF NOT EXISTS item_meta(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  item_key TEXT NOT NULL,
  name TEXT NOT NULL,
  tier TEXT DEFAULT '',
  image_id TEXT DEFAULT '',
  updated_at TEXT,
  PRIMARY KEY(adventure_id, item_key)
);

-- Modo DM: intenções dos jogadores ficam fora da tabela actions até a aprovação.
ALTER TABLE adventures ADD COLUMN dm_mode INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS pending_intents (
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  type TEXT NOT NULL,
  text TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  action_id INTEGER REFERENCES actions(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  resolved_at TEXT,
  resolved_by TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_pending_intents_adv
  ON pending_intents(adventure_id, status, created_at);

-- Catálogo: snapshots imutáveis, likes e linhagem de remix.
CREATE TABLE IF NOT EXISTS publications(
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN ('scenario', 'adventure')),
  source_id TEXT NOT NULL,
  owner TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT DEFAULT '',
  cover_image TEXT DEFAULT '',
  tags TEXT DEFAULT '[]',
  latest_version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS publication_versions(
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  snapshot TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  cover_image TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  PRIMARY KEY (publication_id, version)
);
CREATE TABLE IF NOT EXISTS publication_likes(
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (publication_id, username)
);
CREATE TABLE IF NOT EXISTS publication_version_delete_guard(
  id INTEGER PRIMARY KEY CHECK (id = 1)
);
INSERT OR IGNORE INTO publication_version_delete_guard(id) VALUES (1);
CREATE INDEX IF NOT EXISTS idx_publications_updated ON publications(updated_at);
CREATE INDEX IF NOT EXISTS idx_publications_source ON publications(kind, source_id, owner);
CREATE INDEX IF NOT EXISTS idx_publication_versions_hash
  ON publication_versions(publication_id, content_hash);
ALTER TABLE scenarios ADD COLUMN parent_publication_id TEXT REFERENCES publications(id) ON DELETE SET NULL;
ALTER TABLE scenarios ADD COLUMN parent_version INTEGER;
ALTER TABLE adventures ADD COLUMN publication_id TEXT REFERENCES publications(id) ON DELETE SET NULL;
ALTER TABLE adventures ADD COLUMN publication_version INTEGER;
CREATE TRIGGER IF NOT EXISTS publication_versions_immutable
BEFORE UPDATE ON publication_versions
BEGIN
  SELECT RAISE(ABORT, 'publication_versions are immutable');
END;
CREATE TRIGGER IF NOT EXISTS publication_versions_no_delete
BEFORE DELETE ON publication_versions
WHEN EXISTS (SELECT 1 FROM publication_version_delete_guard WHERE id = 1)
BEGIN
  SELECT RAISE(ABORT, 'publication_versions are immutable');
END;

-- Mods: conteúdo aditivo com origem; append/scripts só na composição.
CREATE TABLE IF NOT EXISTS mods(
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'public' CHECK(visibility IN ('public', 'private')),
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS mod_versions(
  id TEXT PRIMARY KEY,
  mod_id TEXT NOT NULL REFERENCES mods(id),
  version INTEGER NOT NULL,
  content_hash TEXT NOT NULL,
  package_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(mod_id, version)
);
CREATE TABLE IF NOT EXISTS adventure_mods(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  mod_version_id TEXT NOT NULL REFERENCES mod_versions(id),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
  applied_at TEXT NOT NULL,
  PRIMARY KEY(adventure_id, mod_version_id)
);
ALTER TABLE story_cards ADD COLUMN origin_mod_version_id TEXT REFERENCES mod_versions(id);
ALTER TABLE location_links ADD COLUMN origin_mod_version_id TEXT REFERENCES mod_versions(id);
CREATE INDEX IF NOT EXISTS idx_mods_owner ON mods(owner, updated_at);
CREATE INDEX IF NOT EXISTS idx_mod_versions_mod ON mod_versions(mod_id, version);
CREATE INDEX IF NOT EXISTS idx_adventure_mods_adv ON adventure_mods(adventure_id, enabled);
CREATE INDEX IF NOT EXISTS idx_story_cards_mod_origin ON story_cards(adventure_id, origin_mod_version_id);
CREATE INDEX IF NOT EXISTS idx_location_links_mod_origin ON location_links(adventure_id, origin_mod_version_id);
CREATE TRIGGER IF NOT EXISTS mod_versions_no_update
BEFORE UPDATE ON mod_versions
BEGIN
  SELECT RAISE(ABORT, 'mod_versions are immutable');
END;
CREATE TRIGGER IF NOT EXISTS mod_versions_no_delete
BEFORE DELETE ON mod_versions
BEGIN
  SELECT RAISE(ABORT, 'mod_versions are immutable');
END;

ALTER TABLE scenarios ADD COLUMN world_config TEXT DEFAULT '{}';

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

-- 047: mesa cooperativa (ver migrations/047_coop_rounds.sql)
CREATE TABLE IF NOT EXISTS coop_tables (
  adventure_id TEXT PRIMARY KEY REFERENCES adventures(id) ON DELETE CASCADE,
  enabled INTEGER NOT NULL DEFAULT 0,
  absence_policy TEXT NOT NULL DEFAULT 'wait',
  updated_at TEXT NOT NULL,
  updated_by TEXT NOT NULL DEFAULT '',
  -- 049: lugares, cronômetro, vez pulada e PvP (migrations/049_coop_table_rules.sql)
  max_seats INTEGER NOT NULL DEFAULT 5,
  round_timer_s INTEGER NOT NULL DEFAULT 0,
  turn_timeout_s INTEGER NOT NULL DEFAULT 0,
  pvp INTEGER NOT NULL DEFAULT 0,
  turn_seen_user TEXT NOT NULL DEFAULT '',
  turn_since TEXT,
  chat_rev INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS coop_rounds (
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  number INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  gm_note TEXT NOT NULL DEFAULT '',
  resolver TEXT NOT NULL DEFAULT '',
  before_seq INTEGER,
  combined_text TEXT NOT NULL DEFAULT '',
  action_id INTEGER REFERENCES actions(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  started_at TEXT,
  resolved_at TEXT,
  timer_started_at TEXT,
  npc_lines TEXT NOT NULL DEFAULT '[]',
  UNIQUE (adventure_id, number)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_coop_rounds_live
  ON coop_rounds(adventure_id) WHERE status != 'resolved';

CREATE TABLE IF NOT EXISTS coop_intents (
  round_id TEXT NOT NULL REFERENCES coop_rounds(id) ON DELETE CASCADE,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  client_id TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL,
  text TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ready',
  gm_reply TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (round_id, username)
);

CREATE INDEX IF NOT EXISTS idx_coop_intents_client
  ON coop_intents(adventure_id, username, client_id);

CREATE TABLE IF NOT EXISTS coop_chat (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  client_id TEXT NOT NULL,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'chat',
  to_user TEXT NOT NULL DEFAULT '',
  reply_to INTEGER,
  edited_at TEXT,
  deleted_at TEXT,
  UNIQUE (adventure_id, username, client_id)
);

CREATE TABLE IF NOT EXISTS coop_invites (
  code TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked_at TEXT
);

-- 055: comunidade (ver migrations/055_community.sql)
ALTER TABLE publications ADD COLUMN status TEXT NOT NULL DEFAULT 'published';
ALTER TABLE publications ADD COLUMN visibility TEXT NOT NULL DEFAULT 'public';
ALTER TABLE publications ADD COLUMN remixable INTEGER NOT NULL DEFAULT 1;
ALTER TABLE publications ADD COLUMN content_rating TEXT NOT NULL DEFAULT 'livre';
ALTER TABLE publications ADD COLUMN long_description TEXT NOT NULL DEFAULT '';
ALTER TABLE publications ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS publication_bookmarks(
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (publication_id, username)
);
CREATE TABLE IF NOT EXISTS publication_feedback(
  id TEXT PRIMARY KEY,
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
  comment TEXT NOT NULL DEFAULT '',
  version INTEGER,
  adventure_id TEXT,
  turn_seq INTEGER,
  reply TEXT NOT NULL DEFAULT '',
  reply_by TEXT NOT NULL DEFAULT '',
  replied_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_publication_feedback_pub
  ON publication_feedback(publication_id, created_at);
CREATE TABLE IF NOT EXISTS scene_shares(
  token TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  owner TEXT NOT NULL,
  from_seq INTEGER NOT NULL,
  to_seq INTEGER NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  is_public INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_scene_shares_adventure
  ON scene_shares(adventure_id, created_at);
CREATE TABLE IF NOT EXISTS follows(
  follower TEXT NOT NULL,
  author TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (follower, author)
);
CREATE INDEX IF NOT EXISTS idx_follows_author ON follows(author);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  read_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_notifications_user
  ON notifications(user, read_at, id);
CREATE TABLE IF NOT EXISTS user_prefs(
  username TEXT PRIMARY KEY,
  prefs_json TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL
);
ALTER TABLE coop_tables ADD COLUMN open_table INTEGER NOT NULL DEFAULT 0;
ALTER TABLE coop_tables ADD COLUMN open_note TEXT NOT NULL DEFAULT '';
-- 058: regra do tempo esgotado com mestre e pausa do cronômetro (migrations/058_coop_gm_timer.sql)
ALTER TABLE coop_tables ADD COLUMN gm_timeout TEXT NOT NULL DEFAULT 'resolve';
ALTER TABLE coop_rounds ADD COLUMN timer_paused_at TEXT;
-- 061: trecho compartilhado por quem joga na mesa e partidas que não somem
-- com o save (migrations/061_scene_share_players_plays.sql).
ALTER TABLE scene_shares ADD COLUMN created_by TEXT NOT NULL DEFAULT '';
ALTER TABLE coop_tables ADD COLUMN scene_share_players TEXT NOT NULL DEFAULT 'accounts';
CREATE TABLE IF NOT EXISTS publication_plays(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  publication_id TEXT NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  adventure_id TEXT NOT NULL UNIQUE,
  username TEXT NOT NULL DEFAULT '',
  version INTEGER,
  turns INTEGER NOT NULL DEFAULT 0,
  completed INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_publication_plays_pub
  ON publication_plays(publication_id, username);
-- Conversa privada com NPC e voz por jogador (migration 052).
ALTER TABLE npc_memories ADD COLUMN username TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS user_voice_prefs (
  username TEXT PRIMARY KEY,
  voice_speed REAL NOT NULL DEFAULT 1.0,
  voice_volume REAL NOT NULL DEFAULT 1.0,
  updated_at TEXT NOT NULL
);
-- Lixeira de aventuras, heróis salvos e refazer (migration 051).
ALTER TABLE adventures ADD COLUMN deleted_at TEXT;

CREATE INDEX IF NOT EXISTS idx_adventures_deleted ON adventures(deleted_at);

CREATE TABLE IF NOT EXISTS saved_heroes (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  name TEXT NOT NULL,
  background TEXT NOT NULL DEFAULT '',
  sheet TEXT NOT NULL DEFAULT '{}',
  portrait_prompt TEXT NOT NULL DEFAULT '',
  voice TEXT NOT NULL DEFAULT '',
  portrait_path TEXT NOT NULL DEFAULT '',
  portrait_media_type TEXT NOT NULL DEFAULT '',
  level INTEGER NOT NULL DEFAULT 1,
  items TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_saved_heroes_owner ON saved_heroes(owner, updated_at);

CREATE TABLE IF NOT EXISTS redo_stash (
  adventure_id TEXT PRIMARY KEY REFERENCES adventures(id) ON DELETE CASCADE,
  payload TEXT NOT NULL,
  created_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

-- Mídia (migration 056): versões da arte de cena, galeria, imagens de mundo,
-- fila de mídia e trilha no servidor.
CREATE TABLE IF NOT EXISTS scene_art_current(
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  scene_ref TEXT NOT NULL,
  image_id TEXT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
  previous_image_id TEXT DEFAULT '',
  updated_at TEXT,
  PRIMARY KEY(adventure_id, scene_ref)
);

CREATE TABLE IF NOT EXISTS image_favorites(
  username TEXT NOT NULL,
  image_id TEXT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
  collection TEXT NOT NULL DEFAULT '',
  created_at TEXT,
  PRIMARY KEY(username, image_id, collection)
);

ALTER TABLE images ADD COLUMN uploaded_by TEXT DEFAULT '';

CREATE TABLE IF NOT EXISTS media_images(
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL DEFAULT '',
  scope TEXT NOT NULL DEFAULT 'scenario',
  scenario_id TEXT REFERENCES scenarios(id) ON DELETE CASCADE,
  kind TEXT NOT NULL DEFAULT 'portrait',
  title TEXT DEFAULT '',
  prompt TEXT DEFAULT '',
  file_path TEXT NOT NULL,
  provider TEXT DEFAULT '',
  width INTEGER,
  height INTEGER,
  media_type TEXT DEFAULT 'image/png',
  created_at TEXT
);

CREATE TABLE IF NOT EXISTS media_jobs(
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL DEFAULT '',
  scenario_id TEXT REFERENCES scenarios(id) ON DELETE CASCADE,
  adventure_id TEXT REFERENCES adventures(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  ref TEXT DEFAULT '',
  payload TEXT DEFAULT '{}',
  result TEXT,
  error TEXT,
  created_at TEXT,
  started_at TEXT,
  finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_media_jobs_queue ON media_jobs(status, created_at);

CREATE TABLE IF NOT EXISTS soundtrack_tracks(
  id TEXT PRIMARY KEY,
  scenario_id TEXT REFERENCES scenarios(id) ON DELETE CASCADE,
  adventure_id TEXT REFERENCES adventures(id) ON DELETE CASCADE,
  owner TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  use TEXT NOT NULL DEFAULT '',
  file_path TEXT NOT NULL,
  mime TEXT NOT NULL DEFAULT 'audio/mpeg',
  duration REAL,
  size INTEGER,
  source TEXT NOT NULL DEFAULT 'upload',
  created_at TEXT
);
-- 053: documento de origem, revisões do rascunho e lixeira de cenários.
CREATE TABLE IF NOT EXISTS scenario_sources (
  scenario_id TEXT PRIMARY KEY REFERENCES scenarios(id) ON DELETE CASCADE,
  format TEXT NOT NULL DEFAULT 'voyage-v38',
  engine_version TEXT NOT NULL DEFAULT '',
  document TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scenario_revisions (
  id TEXT PRIMARY KEY,
  scenario_id TEXT NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  content_hash TEXT NOT NULL,
  snapshot TEXT NOT NULL,
  author TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  restored_from TEXT,
  UNIQUE (scenario_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_scenario_revisions_head
  ON scenario_revisions(scenario_id, seq DESC);

ALTER TABLE scenarios ADD COLUMN deleted_at TEXT;
-- 054: overrides de mods, ordem, log de edições, notas, chaves de API, assistente
-- (ver migrations/054_mod_overrides_edit_log_studio.sql)
-- Valor que um mod sobrescreveu ou removeu numa aventura. Desligar ou remover o
-- mod devolve `before_json`. Uma linha por alvo e por mod, na ordem em que entrou.
CREATE TABLE IF NOT EXISTS adventure_mod_overrides(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  mod_version_id TEXT NOT NULL,
  target_kind TEXT NOT NULL,
  target_id TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mod_overrides_adv ON adventure_mod_overrides(adventure_id, id);

ALTER TABLE adventure_mods ADD COLUMN position INTEGER NOT NULL DEFAULT 0;
ALTER TABLE adventure_mods ADD COLUMN previous_version_id TEXT;
ALTER TABLE mods ADD COLUMN deleted_at TEXT;

-- Edição feita pelos painéis do dono, para desfazer sem desfazer turnos.
CREATE TABLE IF NOT EXISTS edit_log(
  id TEXT PRIMARY KEY,
  adventure_id TEXT NOT NULL REFERENCES adventures(id) ON DELETE CASCADE,
  actor TEXT NOT NULL DEFAULT '',
  target_kind TEXT NOT NULL,
  target_id TEXT NOT NULL DEFAULT '',
  label TEXT NOT NULL DEFAULT '',
  before_json TEXT,
  after_json TEXT,
  created_at TEXT NOT NULL,
  undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_edit_log_adv ON edit_log(adventure_id, created_at DESC);

-- Bloco de notas do autor: nunca exportado, publicado nem enviado ao narrador.
ALTER TABLE scenarios ADD COLUMN notes TEXT DEFAULT '';

-- Chaves de API para ferramentas de autor. Só o hash fica guardado.
CREATE TABLE IF NOT EXISTS api_keys(
  id TEXT PRIMARY KEY,
  user TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL DEFAULT '',
  prefix TEXT NOT NULL DEFAULT '',
  scope TEXT NOT NULL DEFAULT 'author',
  created_at TEXT NOT NULL,
  last_used_at TEXT,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_api_keys_user ON api_keys(user, created_at DESC);

-- Patch do assistente aplicado ao mundo de um cenário, com o JSON de antes.
CREATE TABLE IF NOT EXISTS world_assist_log(
  id TEXT PRIMARY KEY,
  scenario_id TEXT NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
  actor TEXT NOT NULL DEFAULT '',
  request TEXT NOT NULL DEFAULT '',
  summary_json TEXT NOT NULL DEFAULT '[]',
  before_json TEXT NOT NULL,
  after_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_world_assist_scenario ON world_assist_log(scenario_id, created_at DESC);

-- Voz do mundo escolhida para a ficha da aventura (world.voices[].id). A voz
-- do servidor continua em `voice`; por este id a fala sai na velocidade que o
-- autor declarou. Vazio: voz escolhida à mão.
ALTER TABLE story_cards ADD COLUMN world_voice_id TEXT DEFAULT '';
-- 057: capa do próprio cenário (pacote restaurado e cópia conservam a capa).
ALTER TABLE scenarios ADD COLUMN cover_image TEXT DEFAULT '';
