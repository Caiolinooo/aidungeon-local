# Mundo vivo: contratos para o enxame (fases 1 a 4 de uma vez)

Leia junto com:
- o spec: `docs/superpowers/specs/2026-12-09-mundo-vivo-npcs-design.md`;
- o plano da fase 1: `docs/superpowers/plans/2026-12-09-mundo-vivo-fase-1-cena-viva.md`.

Os nomes, as assinaturas e os valores do plano da fase 1 valem como contrato. Este documento acrescenta o que as fases 2 a 4 precisam. Quando houver conflito com o spec, este documento vence; o motivo está escrito ao lado.

## Regras para todos os agentes

- **Arquivos:** edite só os arquivos da sua tarefa (tabela "Quem mexe em quê"). Precisa de algo de outro dono? Use a interface descrita aqui; se ela ainda não existir no disco, escreva o seu código contra a assinatura e cubra seus testes com `monkeypatch`.
- **Git:** não faça commit, `git add`, `git stash` nem `git checkout` de nada. O orquestrador faz os commits.
- **Testes:** rode só os seus arquivos de teste:
  `unshare -r -n sh -c 'ip link set lo up; TMPDIR=/dev/shm/aidl-pytest nice -n 10 backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/SEU_ARQUIVO.py'`,
  a partir de `/mnt/DEV/Projeto/aidungeon-local`. A suíte inteira só roda na etapa de integração. No frontend, rode em `frontend/`: `node --test tests/SEU_ARQUIVO.test.js`.
- **Ferramentas:** em `/mnt`, `sed -i` falha. Edite com as ferramentas de edição ou com Python.
- **Textos:** os textos de interface e os textos que o jogador lê ficam em português do Brasil, com acentos. Comentários em português, curtos, no estilo do repo.
- **Custo de IA:** nenhuma chamada de IA nova por turno. A IA nova só roda em jobs (`npc_profile`, `world_chronicle`) com o papel `life`.

## Estado compartilhado

### Tempo

- Minuto absoluto do jogo: `(day - 1) * 1440 + minute` (`clock.now`).

### `sim_state["life"]`

- `world_on: True`: vida do mundo e necessidades ligadas.
  - O mundo desliga com `world["life"]["enabled"] is False`.
  - O mundo desliga as necessidades com `world["survival"]["enabled"] is False`.
- `enabled`: chave antiga. **Não controla mais nada.** Fica gravada só por compatibilidade, e o interruptor da UI sai.
- `day`, `minute`, `wage_per_hour`, `reactions`, `relations_day`: como hoje.
- `relations`: migrada para as fichas, depois esvaziada.
- `weather_override`: `{"day": int, "weather": str}`.
- `npcs[card_id]`:

  ```
  {"name", "needs": {7 necessidades}, "deprivation": {"fome": h, "sede": h, "energia": h},
   "place": id do card de local | "", "place_name", "activity", "reason", "agenda_next",
   "desires": [desire], "pinned_until": int, "dormant": bool}
  ```

- `events`: lista de evento, com teto de 300.
- `known`: `[{"id", "seen": bool}]`, os eventos que o jogador conhece.
- `chronicle`: `{"last_day": int}`.

### Jogador

- `sim_state["actors"][actor_key]` ganha `needs` (as 7) e `deprivation`.
- Em aventura **sem pacote de regras**, crie um actor mínimo `{"name": <nome do personagem ou usuário>, "needs": {...}, "deprivation": {...}}` com `state.actor_key(user)`. Ele não ganha PV.

### Fichas

**Personagem (`sheet`):**
- `feelings`: lista de itens, com o formato do plano da fase 1.
- `life_profile`:

  ```
  {"traits": {7 traços 0-100}, "desires": [desire], "home": card_id | "",
   "work": card_id | "", "nature": nature, "source_hash": str}
  ```

- `status` continua `alive | dead | missing`.

**Local (`sheet`):** `place_kind`, `covered` e `scarcity` são opcionais e podem ser editados pelo dono.

### Formatos

```
desire = {"kind": DESIRE_KINDS, "target": card_id | "player" | "", "target_name": str,
          "intensity": 1-100, "progress": 0-100, "origin": str (até 120 caracteres),
          "since_day": int, "blocked": int}

nature = {"needs": {need: "normal" | "none" | {"replaced_by": str}}, "death": "mortal" | "immortal" | "revives",
          "revive": {"source": str, "uses": int} | None, "weaknesses": [str], "sources": [str], "label": str}

event  = {"id", "day", "minute", "place", "place_name", "actors": [card_id], "kind", "importance": 1-5,
          "text", "prose": str | "", "witnesses": [card_id], "known_by": [card_id], "public": bool}
```

## Módulos novos

### `backend/app/sim/clock.py`, `backend/app/sim/environment.py`, `backend/app/npc_feelings.py`

Exatamente como nas tarefas 1 a 3 do plano da fase 1.

### `backend/app/sim/nature.py`

**Interface:**

```python
NEED_KEYS = ("fome", "sede", "energia", "higiene", "social", "diversao", "bexiga")
DEFAULT: dict   # tudo "normal", death "mortal", revive None, listas vazias, label ""
def normalize(raw) -> dict
def from_keywords(sheet: dict, items: list[str] = (), effects: list[str] = (), powers: list[str] = ()) -> dict
def combine(*natures: dict) -> dict
def need_rule(nature: dict, need: str) -> str | dict
def resolve_death(nature: dict, cause: str) -> dict   # {"result": "dies" | "survives" | "revives", "reason": str, "used": str | None}
def after_revive(nature: dict) -> dict
def describe(nature: dict) -> str   # "" quando é tudo comum; senão algo como "Vampiro: só sangue; fraco ao sol"
```

**`combine`:**
- `none` vence `normal`.
- `replaced_by` vence `normal`.
- `death`: `immortal` vence `revives`, que vence `mortal`.
- `revive`: soma os usos.
- `weaknesses` e `sources`: união.

**`resolve_death`:**
1. Se uma fraqueza bate com a causa (casefold, substring em qualquer direção), o resultado é `dies`, mesmo para imortal.
2. Se `death == "immortal"`, o resultado é `survives`.
3. Se há `revive` com `uses > 0`, o resultado é `revives` e `used = source`.
4. Senão, `dies`.

Causas usadas pelo motor: `pv`, `sede`, `fome`, `briga`, `perigo`, `doença`, `velhice`, `narrada`.

**Palavras-chave** (regex sem diferenciar maiúsculas, procuradas em `class`, `race`, `species`, `especie`, `entry`, `notes`, `personality`, `background`, `body` e `condition` da ficha):

| Padrão | Natureza |
|---|---|
| `vampir` | fome none; sede `{"replaced_by": "sangue"}`; imortal; fraquezas: luz do sol, estaca no coração, fogo |
| `\bdeus\b\|deusa\|divindade\|\bgod\b\|goddess\|deity` | todas as necessidades none; imortal |
| `morto-vivo\|zumbi\|esqueleto\|lich\|undead\|zombie\|skeleton` | fome, sede, energia, higiene e bexiga none; mortal; fraquezas: fogo, luz sagrada |
| `fantasma\|espectro\|ghost\|specter` | todas none; imortal; fraqueza: exorcismo |
| `androide\|robô\|robo\b\|android\|robot` | fome, sede, higiene e bexiga none; energia `{"replaced_by": "bateria"}`; mortal |
| `imortal\|immortal` | imortal |

**Itens:**
- `anel de imortalidade`, `ring of immortality` ou `amuleto da imortalidade` no inventário ou equipado: imortal, com `sources` igual a `"item: <nome>"`.
- `poção de ressurreição`, `pena de fênix`, `phoenix`, `elixir da vida` no inventário: `revive` com 1 uso por unidade.

**Efeitos ativos** (`consequences.active_effects(adventure, target=nome)`, campo de texto):
- `imortal` dá imortal.
- `ressuscit` ou `revive` dá revive com 1 uso.
- A poção da imortalidade **bebida** vira efeito. Se só estiver no inventário, não faz nada.

### `backend/app/sim/survival.py`

**Interface:**

```python
DEFAULT_SETTINGS = {"enabled": True, "thirst_weak_days": 1, "thirst_death_days": 3,
                    "hunger_weak_days": 3, "hunger_death_days": 21, "sleepless_collapse_days": 3}
def settings(state: dict) -> dict              # seção "survival" do mundo sobre os padrões
def stage(value: float) -> str                 # "ok" ≥60, "leve" ≥25, "forte" ≥10, "critico" <10
def track(needs: dict, deprivation: dict, minutes: int, nature: dict) -> dict
def conditions(deprivation: dict, settings: dict) -> list[dict]   # [{"kind", "label", "penalty"}]
def lethal(deprivation: dict, settings: dict) -> str | None        # "sede" | "fome" | None
def stage_labels(needs: dict, nature: dict) -> list[dict]          # só as que não estão ok: [{"need", "stage", "label"}]
def warnings(needs: dict, deprivation: dict, settings: dict, nature: dict) -> list[str]
def scarcity_of(state: dict, place_card: dict | None = None) -> str   # "fartura" | "normal" | "escassez" | "fome"
def can_consume(activity: str, *, place_kind: str, inventory: list[str], gold: int, scarcity: str, nature: dict) -> bool
```

**`track`:**
- Soma horas em zero para `fome`, `sede` e `energia` (a `sede` substituída conta do mesmo jeito).
- Zera o contador quando a necessidade sobe acima de 0.
- Ignora necessidades com regra `none`.

**`conditions`:**

| Condição | Kind | Penalidade |
|---|---|---|
| Fraqueza | `fraqueza` | 1 |
| Desidratação | `desidratacao` | 2 |
| Desnutrição | `desnutricao` | 2 |
| Exaustão | `exaustao` | 2 |

**`stage_labels`** (rótulos):

| Necessidade | Estágios |
|---|---|
| sede | Com sede / Com muita sede / Desidratando |
| fome | Com fome / Faminto / Morrendo de fome |
| energia | Cansado / Exausto / Desabando |
| as outras | "Precisa de higiene", "Sozinho", "Entediado", "Apertado" no estágio forte ou crítico |

Necessidade substituída usa o nome da fonte: "Com sede de sangue", "Bateria fraca".

**`warnings`** (frases prontas para o jogador): "Você está desidratando: 1 dia sem beber.", "Sem comer há 4 dias: você está desnutrido.", e assim por diante.

**`can_consume`** (rótulos válidos de `scarcity`: `fartura`, `normal`, `escassez`, `fome`):
- `eat` e `drink`:
  - valem em `comida_bebida` com `gold ≥ 1`, salvo `scarcity == "fome"` (fome extrema);
  - valem em `moradia`, salvo `scarcity` igual a `escassez` ou `fome`;
  - `drink` também vale em `ermo` quando o lugar tem água no nome ou no texto (rio, lago, fonte, poço, river, lake, well, spring);
  - valem com item de comida ou bebida no inventário (pão, carne, ração, fruta, água, cantil, vinho, cerveja, food, water, ration).
- `feed` (necessidade substituída): precisa de um alvo vivo presente. O motor decide; aqui só devolve `True` quando `place_kind != "moradia"`.

### `backend/app/sim/news.py`

**Interface:**

```python
EVENT_KINDS = ("conversa", "ajuda", "fofoca", "negocio", "flerte", "discussao", "reconciliacao", "romance",
               "briga", "desejo_realizado", "desejo_frustrado", "morte", "fome", "roubo", "mudanca", "chegada")
def record(life: dict, event: dict) -> dict
def template(event: dict, names: dict[str, str]) -> str
def spread(life: dict, groups: dict[str, list[str]], rng) -> int
def player_learns(life: dict, *, place_id: str, present_ids: list[str], place_kind: str) -> list[str]
def known(life: dict, limit: int = 20) -> list[dict]   # [{"id", "day", "clock", "text", "importance", "new"}]
def mark_seen(life: dict) -> None
```

**`record`:**
- Gera o id `f"e{day}-{minute}-{n}"`.
- Estoura o teto de 300: sai primeiro o mais antigo com `importance < 3`, depois o mais antigo de todos.

**`spread`:**
- Grupos de pessoas no mesmo lugar.
- Para cada par, com chance `0.15 × importance`, quem conhece passa adiante os 2 eventos mais importantes que o outro não conhece.

**`player_learns`:**
- O jogador conhece:
  - eventos que algum presente conhece, com chance 1.0 em `comida_bebida` e `comercio` e 0.5 nos outros lugares (rng com a seed `f"{seed}:{now}"`, ou deterministicamente os 2 mais importantes);
  - eventos `public` com `importance ≥ 4`.
- Até 2 novos por chamada.

**`known`:** usa `prose` quando houver; senão, `text`.

### `backend/app/sim/npc_sim.py` (núcleo sem IA)

**Interface:**

```python
TRAITS = ("sociavel", "corajoso", "empatico", "ambicioso", "impulsivo", "leal", "curioso")
DESIRE_KINDS = ("riqueza", "status", "amor", "vinganca", "seguranca", "conhecimento", "fe",
                "liberdade", "proteger", "fama", "pertencer", "sangue")
MAX_ACTIVE = 40
def profile_of(card: dict) -> dict          # life_profile com padrões (traços 50) e nature via nature.from_keywords
def assign_places(life: dict, cards: list[dict], locations: list[dict]) -> None
def step(state: dict, *, cards: list[dict], locations: list[dict], slice_min: int, hour: int,
         now: int, rng, pinned: set[str]) -> dict
```

**Retorno de `step`:**

```python
{"events": [event], "feelings": {card_id: [item cru para npc_feelings.normalize]},
 "relations": [{"a": id, "b": id, "trust": int, "fear": int, "affinity": int, "reason": str}],
 "deaths": [{"card_id": id, "cause": str}], "desires": {card_id: [desire]}}
```

**`step` faz:**
1. Ação por utilidade para cada NPC ativo (não `dormant`, não morto ou sumido, não preso em `pinned`).
2. Encontros por lugar.
3. Avanço de desejos.
4. Necessidades e privação, via `survival` e `nature`.
5. Morte com causa:
   - `survival.lethal`;
   - briga grave: chance 0.02 numa briga entre impulsivos com raiva;
   - lugar `perigo`: 0.001 por hora.
   - Toda morte passa por `nature.resolve_death`.
   - `world["life"]["offscreen_deaths"] is False` desliga.

**`step` não grava fichas.** Quem chama aplica os sentimentos, as relações e as mortes (veja `life.advance` na onda 3).

**Utilidade, encontros e desejos:** siga o spec 6.8. Os pesos ficam a critério do agente, documentados em constantes no topo do arquivo, e os testes provam o comportamento:
- faminto vai comer;
- de noite dorme em casa;
- chuva puxa para lugar coberto;
- raiva e ressentimento podem gerar briga;
- afinidade alta mais paixão gera romance;
- desejo em 100 gera evento `desejo_realizado`;
- relações sobem **e descem**.

**`assign_places`:**
1. `life_profile.home` e `life_profile.work` quando apontam para cards de local que existem.
2. Senão, a profissão aponta para um tipo de lugar (guarda: `seguranca`; taverneiro: `comida_bebida`; ferreiro: `trabalho`; mercador: `comercio`; sacerdote: `culto`; bardo: `encontro`).
3. Senão, a casa vai para o primeiro `moradia` e, sem nenhum, para `""`.
4. Mundo sem nenhum card de local: lugares genéricos como hoje.

**Dormentes:** acima de 40 NPCs, ficam ativos os 40 com `sheet.life.last_tick` mais recente.

**Meta de desempenho:** menos de 50 ms por hora de jogo com 40 NPCs. Escreva um teste que meça isso com folga (por exemplo, menos de 0,5 s para 24 horas).

### `backend/app/npc_profile.py` (job com IA, papel `life`)

**Interface:**

```python
def inputs_hash(card: dict, items: list[str], effects: list[str], powers: list[str]) -> str
def needs_profile(card: dict, digest: str) -> bool
def build_prompt(cards: list[dict], location_titles: list[str], world_text: str) -> list[dict]
def apply(conn, adventure_id: str, card: dict, data: dict, digest: str) -> dict
def run(adventure_id: str, transport=None) -> dict      # executor do job "npc_profile"
def enqueue_missing(conn, adventure_id: str) -> dict | None
```

**`run`:**
- Lote de até 6 cards de personagem (o do jogador também) que precisam de perfil.
- Pede em JSON estrito: `traits`, `desires` (até 3), `home` e `work` (títulos entre os locais existentes, ou vazio), e `nature` com o formato acima.
- Se a IA falhar, usa `from_keywords` e traços 50.
- O papel `life` cai no modelo da crônica quando não está configurado.

**`enqueue_missing`:** é chamado depois do turno (onda 3) e quando um card é criado ou editado.

### `backend/app/world_chronicle.py` (job com IA, papel `life`)

**Interface:**

```python
def run(adventure_id: str, transport=None) -> dict   # executor do job "world_chronicle"
def enqueue_if_due(conn, adventure_id: str) -> dict | None
```

**`run`:**
- Pega até 8 eventos com `importance ≥ 3` e sem `prose`, dos dias desde `chronicle.last_day`.
- Uma chamada de IA escreve `prose`: uma frase no idioma da história, sem inventar fatos.
- Até 3 reflexões viram `npc_memories` com `kind` `reflection`.
- Grava o `sim_state` dentro de `game_engine.appending(adventure_id)` e atualiza `last_day`.
- Se a IA falhar, mantém o `text` dos modelos de frase.

**Regras de uso:**
- `enqueue_if_due` só é chamado pelo gancho do turno (onda 3), nunca pelo worker de tempo automático.
- Não enfileira se já houver um job ativo.
- O job antigo `npc_day_tick` continua em `JOB_TYPES`, mas o executor dele passa a chamar `world_chronicle.run`.
- O enfileiramento a cada 5 turnos (`_maybe_auto_tick`) sai.

### Papel de IA `life`

- `llm_client.ROLES` ganha `"life"`.
- `settings_store.ROLE_GROUPS` ganha `"world": ("life",)`.
- Quando o papel `life` não tem modelo próprio, usa o da `chronicle`. Implemente seguindo como os papéis resolvem hoje em `settings_store`/`llm_client`.
- Na tela de configurações, o grupo aparece como "Vida do mundo".

## Contratos do backend para o frontend

- **`POST /api/adventures/{id}/scene`:** como na tarefa 7 do plano da fase 1 (`environment` e `cast[].feeling`).
- **`GET /api/adventures/{id}/sim/hud`** ganha:

  ```
  "clock": {"day", "clock", "hour", "weekday", "season", "weather", "weather_label"} | null,
  "body": {"stages": [{"need", "stage", "label"}], "warnings": [str], "nature": str} | null
  ```

  Aqui `nature` é `nature.describe`.
  - **Importante:** `presentHud` hoje devolve `null` sem `engine`. A HUD passa a devolver `engine: true` sempre que `world_on`.
- **`GET /api/adventures/{id}/sim`**, chave `life`, ganha `world_on`, `weather`, `weather_label` e `news` (`news.known`).
  - Cada item de `npcs[]` ganha `place_name`, `desires: [{kind, label, target_name, progress}]` e `deprivation`.
  - `needs` passa a ter `sede`.
- **Efeitos do turno** (`resolution.effects`), kinds novos:
  - `need`: tom `bad`, rótulo vindo de `stage_labels` ou `warnings`;
  - `revive`: tom `info`, "Voltou à vida", com a fonte no `detail`;
  - `immortal`: tom `info`, "Não pode morrer", com a fonte no `detail`;
  - `death`: tom `bad`, "Morreu".
  - O frontend precisa reconhecê-los em `EFFECT_ICONS`.

## Quem mexe em quê

### Onda 1: só arquivos novos, todos em paralelo

| Tarefa | Arquivos |
|---|---|
| clock | `backend/app/sim/clock.py`, `tests/test_sim_clock.py` |
| env | `backend/app/sim/environment.py`, `backend/app/starter_worlds/estacao_helio_9.json`, `tests/test_sim_environment.py` |
| feel | `backend/app/npc_feelings.py`, `tests/test_npc_feelings.py` |
| nature | `backend/app/sim/nature.py`, `tests/test_sim_nature.py` |
| survival | `backend/app/sim/survival.py`, `tests/test_sim_survival.py` |
| news | `backend/app/sim/news.py`, `tests/test_sim_news.py` |
| front-helpers | `frontend/src/components/sceneEnvView.js`, `frontend/src/components/lifeView.js` (rótulos de necessidade, desejo, notícia, natureza e avisos), `frontend/tests/sceneEnvView.test.js`, `frontend/tests/lifeView.test.js` |

### Onda 2: integrações paralelas, cada uma com arquivos próprios

| Tarefa | Arquivos |
|---|---|
| turn | `backend/app/game_engine.py` (tarefa 4: `_advance_world_clock`), `backend/app/npc_life.py` (tarefa 5), `tests/test_world_clock_turn.py`, `tests/test_npc_life.py` |
| stance | `backend/app/npc_bonds.py`, `backend/app/sim/combat.py`, `backend/app/scene.py` (tarefas 6 e 7), `tests/test_npc_bonds.py`, `tests/test_sim_combat.py`, `tests/test_scene.py` |
| context | `backend/app/context_builder.py`, `backend/app/npc_gate.py` (tarefa 8), `tests/test_context_builder.py`, `tests/test_npc_gate.py` |
| npcsim | `backend/app/sim/npc_sim.py`, `tests/test_sim_npc_sim.py` |
| jobs | `backend/app/npc_profile.py`, `backend/app/world_chronicle.py`, `backend/app/jobs.py`, `backend/app/db.py` (só `JOB_TYPES`), `backend/app/llm_client.py`, `backend/app/settings_store.py`, `tests/test_npc_profile.py`, `tests/test_world_chronicle.py` |
| front | `frontend/src/components/MiniHud.jsx`, `SceneBackdrop.jsx`, `drawer/NpcsTab.jsx`, `drawer/npcBondView.js`, `drawer/SimTab.jsx`, `TurnResultCard.jsx`, `turnResultView.js`, a tela de configurações dos papéis de IA (`grep -rn "role_groups\|chronicle" frontend/src/pages/Settings*`), `frontend/src/pages/Play.jsx` (só o repasse de props); testes em `frontend/tests` |

### Onda 3: motor; um dono, em sequência

| Tarefa | Arquivos |
|---|---|
| body-world | `backend/app/sim/life.py`, `backend/app/sim/intent.py`, `backend/app/sim/engine.py`, `backend/app/sim/ending.py`, `backend/app/sim/runtime.py`, `backend/app/sim/triggers.py`, `backend/app/sim/effects.py`, `backend/app/routes/sim.py`, `backend/app/npc_chronicle.py` (só a morte do personagem do jogador), `backend/app/game_engine.py` (os ganchos abaixo) e os testes `tests/test_sim_life.py`, `tests/test_sim_routes.py`, `tests/test_sim_engine*.py`, `tests/test_living_world.py` (novo) |

O que a onda 3 faz:

1. **Necessidades.** `life.NEEDS` ganha `sede`: taxa base −6/h; atividade `drink` `{"sede": +300, "bexiga": −10}`; atividade `feed` `{necessidade substituída: +200}`. `intent.ACTIVITIES` ganha `drink` e `feed`.
2. **`life.advance(state, minutes, activity, actor_key_, cards, rng, ctx_npc_chance=0.25, *, locations=(), pinned=frozenset(), now=None)`** passa a:
   - aplicar `nature` (regras de necessidade) e `survival.track` ao jogador e aos NPCs;
   - chamar `npc_sim.step` a cada fatia de hora;
   - devolver os campos antigos mais `"events"`, `"deaths"`, `"warnings"`, `"conditions"`, `"feelings"`, `"relations"` e `"desires"`, para quem chama aplicar nas fichas.
3. **Gancho do relógio.** `game_engine._advance_world_clock` passa a chamar `life.advance` (necessidades e NPCs) quando o motor de regras não avançou o tempo neste turno. Ele:
   - escolhe a atividade por palavras da ação (comer, beber, dormir, trabalhar, banho e as equivalentes em inglês);
   - aplica nas fichas os sentimentos (`npc_feelings.merge`), as relações (`progression.update_relation`) e as mortes (`status: dead` e uma memória nos próximos);
   - chama `news.player_learns` e `world_chronicle.enqueue_if_due` quando o dia virou;
   - chama `npc_profile.enqueue_missing`.
   - "O motor avançou" é saber se o payload de resolução deste turno trouxe tempo: passe a informação adiante, não adivinhe.
4. **Motor.**
   - `engine.mechanics = bool(pack_id) and not closing`: o Modo Vida não liga mais o motor, então não aparece chamada de intenção nova em aventuras sem regras.
   - Com pacote, o motor chama `life.advance` sempre que `world_on` (não mais só com `life_on`).
5. **Morte do jogador.**
   - `ending.death_rules`: `permadeath` passa a ser `True` quando o mundo não diz `permadeath: false`.
   - Toda queda a 0 PV, privação letal ou morte narrada do personagem do jogador (a crônica marca `status: dead` no card com `player_username`) passa por `nature.resolve_death`, nesta ordem:
     - `dies` com `permadeath`: `ending.finish(sim, "lose", "O personagem morreu.")` e `PERMADEATH_LINE`;
     - `dies` sem `permadeath` (o mundo tem uma volta própria): segue o fluxo de queda de hoje, com as `instructions` do mundo;
     - `survives`: o narrador recebe "não pode morrer: <fonte>", e a ficha volta a `alive` se a crônica tinha marcado `dead`;
     - `revives`: gasta o uso (remove o item do inventário se a fonte for item) e volta com 1 PV.
6. **Rotas** (`routes/sim.py`): os campos novos da HUD e da view; `PUT /sim/life` continua aceitando chamadas, mas só grava `enabled` (sem efeito).
7. **Gatilhos e migração.** Os gatilhos `relation a|b` leem as fichas (média da `affinity` dos dois lados, convertida para −100 a 100). Na primeira passagem, `life.relations` migra para as fichas e depois é esvaziado.
8. **Efeitos do turno** (`sim/effects.py`): kinds novos `need`, `revive`, `immortal` e `death`.
9. **Migração das aventuras.** No primeiro `ensure` ou `advance` de cada aventura:
   - `world_on` ligado;
   - necessidades de todos em 80 e privação em zero;
   - perfis na fila;
   - `relations` migradas.

### Onda 4: suíte inteira, correção, revisão adversarial, correção

A onda 4 não tem dono fixo de arquivo. Os agentes corrigem o que a suíte ou a revisão apontar.
