# Mundo vivo, fase 1: cena mais viva (plano de implementação)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Toda aventura ganha relógio (com a hora vinda da prosa), clima e tipo de lugar. NPCs ganham sentimentos misturados e uma postura calculada por pontuação. Mestre, narrador, rostos da cena e aba NPCs passam a usar tudo isso, sem nenhuma chamada de IA nova por turno.

**Architecture:**
- **Relógio, clima e lugar** são código puro, em `backend/app/sim/clock.py` e `backend/app/sim/environment.py`. O relógio anda dentro do mesmo commit da narração, em `game_engine`. Assim, desfazer (`canon.restore`, que já restaura `sim_state`) e repetir (`retry`) continuam corretos.
- **Sentimentos** ficam na ficha do card (`sheet["feelings"]`) e o decaimento é calculado na leitura (`backend/app/npc_feelings.py`). Quem escreve é o passe da mente, que roda depois do turno e só manda quem está na cena. Quem lê são a postura, a cena, o narrador e o mestre.
- **Postura:** a função atual vira `_legacy_stance`. A pontuação nova soma um bônus fixo para essa postura antiga mais puxões contínuos, então com entradas neutras o resultado é o de hoje.

**Tech Stack:** Python 3 / FastAPI / SQLite (`backend/app`), pytest (`tests/` na raiz), React + Vite + Tailwind (`frontend/src`), `node --test` (`frontend/tests`).

**Spec:** `docs/superpowers/specs/2026-12-09-mundo-vivo-npcs-design.md`. Esta é a fase 1 da seção 7.

## Global Constraints

- Interface em português do Brasil, com acentos.
- Nenhuma chamada de IA nova por turno. A resposta do adjudicador não ganha campos; ele só recebe até 4 linhas de entrada (`surroundings`).
- A história vence: o relógio só anda para frente, e o clima dito na prosa vale até o fim do dia do jogo.
- Fora do escopo da fase 1:
  - necessidades (o Modo Vida continua como está, `life["enabled"]` mantém o significado atual);
  - desejos, perfis, simulação fora de cena, sede e morte;
  - a troca do `tick_day`.
- Formato do minuto absoluto do jogo: `(day - 1) * 1440 + minute`.
- Item de sentimento na ficha: `{"kind": str, "label": str, "intensity": int 1-100, "toward": "player" | card_id | None, "cause": str (até 120 caracteres), "since": int, "updated": int}`.
- Testes do backend, rodados da raiz do repo: `unshare -r -n sh -c 'ip link set lo up; TMPDIR=/dev/shm/aidl-pytest nice -n 10 backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests'`. Para um arquivo só, troque `tests` pelo caminho.
- Testes do frontend, rodados em `frontend/`: `node --test tests/*.test.js` e `npm run build`.
- Em `/mnt`, `sed -i` falha. Edite com Edit ou com Python.
- Commits por tarefa, em inglês, terminando com `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Primeiro turno de uma aventura crua** (sem `sim_state["life"]` e sem cards de local): o relógio nasce, a linha de ambiente sai sem lugar e nada quebra. Teste na Tarefa 4.
2. **Narração que cita uma hora sem passar o tempo** ("lembrou da noite em que fugiu", "na noite passada"): o relógio não pula. Teste na Tarefa 1.
3. **Resposta da mente com sentimento desconhecido, intensidade fora da faixa ou alvo inexistente:** o item é descartado ou limitado, e o resto é gravado. Testes nas Tarefas 3 e 5.
4. **Desfazer ou repetir um turno:** o relógio não fica adiantado. Testes na Tarefa 4.
5. **Mundo fechado** (`estacao_helio_9`): nunca mostra clima, nem quando a prosa fala em "chuva de meteoros". Teste na Tarefa 2.

---

### Task 1: Relógio do mundo

**Files:**
- Create: `backend/app/sim/clock.py`
- Test: `tests/test_sim_clock.py`

**Interfaces:**
- Consumes: `app.sim.life.clock(minute) -> "HH:MM"`, `app.scene.atmosphere_of(text) -> str` (flags separados por `+`, ex. `"night+rain"`), `app.sim.state.empty()`, `app.sim.life.enable(state, wage)`.
- Produces:
  - `ensure(state: dict, recent_text: str = "") -> dict`: devolve `state["life"]`, criando se faltar.
  - `now(state: dict) -> int`
  - `turn_minutes(action_type: str | None, text: str) -> int`
  - `prose_target(text: str, minute: int) -> tuple[int, int] | None`: devolve `(dias_à_frente, minuto_do_dia)`.
  - `advance(state: dict, minutes: int) -> dict`: devolve `{"from", "to", "day", "crossed_midnight"}`.
  - `after_narration(state: dict, action_type: str | None, player_text: str, narration: str, *, engine_advanced: bool) -> dict`: devolve `{"now", "crossed_midnight", "jumped"}`.

Valores que o spec deixou para quem constrói:

**`ensure`**
- Life nova: `{"enabled": False, "world_on": True, "day": 1, "minute": M, "wage_per_hour": 5, "npcs": {}, "relations": {}, "relations_day": {}}`.
- `M` sai de `atmosphere_of(recent_text)`: 1260 com `night`, 540 com `day`, 480 nos outros casos.
- Life já existente: só põe `world_on = True`; os outros campos ficam como estão.

**`turn_minutes`**
- Por tipo de ação: `say` 5, `do` 15, `story` 10, `None` ou `continue` 10.
- No texto do jogador, sem diferenciar maiúsculas, com esta precedência:
  1. `(\d+)\s*(horas?|hours?)` vale n×60, com teto de 720;
  2. `\b(dorm\w*|durm\w*|sleep\w*)` vale 480 ("durmo" também);
  3. `\b(viaj\w*|travel\w*|jornada)` vale 240;
  4. `\b(esper\w*|wait\w*)` vale 60.

**`prose_target`**
- Regex com limite de palavra, sem diferenciar maiúsculas. Vale a última frase encontrada no texto.

  | Frases | Alvo |
  |---|---|
  | `amanhecer`, `amanheceu`, `ao raiar do dia`, `dawn`, `sunrise`, `daybreak` | 360 |
  | `na manhã seguinte`, `no dia seguinte`, `next morning`, `the next day` | `(1, 480)` |
  | `meio-dia`, `ao meio dia`, `noon`, `midday` | 720 |
  | `entardecer`, `pôr do sol`, `o sol se pôs`, `sunset`, `dusk` | 1080 |
  | `anoitecer`, `anoiteceu`, `a noite caiu`, `nightfall` | 1200 |
  | `meia-noite`, `midnight` | 0 |
  | `de madrugada`, `madrugada adentro` | 180 |
  | `horas depois`, `hours later`, `algumas horas depois` | minuto atual + 180 (relativo) |

- Alvo absoluto menor que o minuto atual:
  - diferença de até 180: devolve `None` (já passou);
  - diferença maior: dia seguinte.
- A palavra "noite" sozinha não move o relógio.

**`advance`**
- Mexe só em `minute` e `day`, nunca em necessidades.
- Faz a volta à meia-noite como `life.advance`.

**`after_narration`**
1. Chama `ensure`.
2. Avança `0` se `engine_advanced`; senão, avança `turn_minutes(action_type, player_text)`.
3. Aplica `prose_target(narration, minuto)` avançando até o alvo.
4. `jumped` é True quando a prosa moveu o relógio.

- [ ] **Step 1: Escrever os testes que falham**

```python
from app.sim import clock, life, state

def test_ensure_creates_world_clock_without_turning_on_needs():
    sim = state.empty()
    got = clock.ensure(sim, "A lua ilumina a noite no cais.")
    assert got is sim["life"] and got["enabled"] is False and got["world_on"] is True
    assert (got["day"], got["minute"]) == (1, 1260)

def test_ensure_keeps_existing_clock():
    sim = state.empty(); life.enable(sim, 5); sim["life"]["minute"] = 600
    clock.ensure(sim, "noite")
    assert (sim["life"]["minute"], sim["life"]["enabled"], sim["life"]["world_on"]) == (600, True, True)

def test_now_is_absolute_minutes():
    sim = state.empty(); clock.ensure(sim); sim["life"].update(day=3, minute=90)
    assert clock.now(sim) == 2 * 1440 + 90

def test_turn_minutes_by_action_and_words():
    assert clock.turn_minutes("say", "Oi") == 5
    assert clock.turn_minutes("do", "Abro a porta") == 15
    assert clock.turn_minutes(None, "") == 10
    assert clock.turn_minutes("do", "Durmo na estalagem") == 480
    assert clock.turn_minutes("do", "Espero 3 horas no cais") == 180

def test_prose_target_moves_forward_only():
    assert clock.prose_target("Ao anoitecer, o porto esvazia.", 840) == (0, 1200)
    assert clock.prose_target("Anoiteceu.", 1260) is None
    assert clock.prose_target("Ao amanhecer partimos.", 1320) == (1, 360)
    assert clock.prose_target("Horas depois, chegam.", 600) == (0, 780)
    assert clock.prose_target("No dia seguinte, o mercado abre.", 1000) == (1, 480)

def test_prose_without_transition_does_not_move_clock():
    assert clock.prose_target("Ela lembrou da noite em que fugiu.", 600) is None
    assert clock.prose_target("Na noite passada ninguém dormiu.", 600) is None

def test_after_narration_engine_advanced_only_applies_prose():
    sim = state.empty(); life.enable(sim, 5); sim["life"]["minute"] = 600
    clock.after_narration(sim, "do", "x", "A porta range.", engine_advanced=True)
    assert sim["life"]["minute"] == 600
    info = clock.after_narration(sim, "do", "x", "Ao anoitecer, o cais esvazia.", engine_advanced=True)
    assert sim["life"]["minute"] == 1200 and info["jumped"] is True

def test_after_narration_crosses_midnight():
    sim = state.empty(); clock.ensure(sim); sim["life"]["minute"] = 1430
    info = clock.after_narration(sim, "do", "Abro a porta", "A porta range.", engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"], info["crossed_midnight"]) == (2, 5, True)
```

- [ ] **Step 2: Rodar e ver falhar.** Rode `tests/test_sim_clock.py` com o comando das Global Constraints. Esperado: `ModuleNotFoundError: app.sim.clock`.
- [ ] **Step 3: Implementar `backend/app/sim/clock.py`** com as assinaturas e as tabelas acima.
- [ ] **Step 4: Rodar e ver passar.** Esperado: 8 passed.
- [ ] **Step 5: Commit**

```bash
git add backend/app/sim/clock.py tests/test_sim_clock.py
git commit -m "Add a world clock that follows the prose"
```

---

### Task 2: Ambiente (clima, tipo de lugar, movimento)

**Files:**
- Create: `backend/app/sim/environment.py`
- Modify: `backend/app/starter_worlds/estacao_helio_9.json` (adicionar `"climate": "nenhum"` no nível de topo do JSON do mundo)
- Test: `tests/test_sim_environment.py`

**Interfaces:**
- Consumes:
  - `clock.ensure`, `clock.now`;
  - `app.sim.rng.ensure(state)["seed"]`;
  - `app.sim.life.weekday_season(day)`;
  - `app.scene.atmosphere_of`;
  - `app.sim.state.load(adventure)`;
  - `app.db.list_cards`, `app.npc_bonds._last_mention(text, name)`.
- Produces:
  - `WEATHER_LABEL: dict[str, str]`
  - `climate_of(state: dict) -> str`
  - `weather_at(state: dict) -> str | None`
  - `note_prose_weather(state: dict, narration: str) -> None`
  - `place_kind_of(card: dict) -> tuple[str, bool | None]`
  - `crowd(place_kind: str, hour: int, present: int) -> str`
  - `current_place(conn, adventure: dict, recent_text: str) -> dict | None`
  - `scene_env(conn, adventure: dict, recent_text: str, present: int) -> dict`
  - `line(env: dict) -> str`
  - `narrator_block(conn, adventure: dict, actions: list[dict]) -> str` (usado na Tarefa 8)

`scene_env` devolve:

```
{"place", "place_kind", "covered", "clock", "hour", "weather", "weather_label", "crowd",
 "flags": {"public", "guards", "night", "wild"}}
```

- `public`: movimento `movimentado` ou `cheio`.
- `guards`: tipo de lugar `seguranca`.
- `night`: hora ≥ 20 ou < 6.
- `wild`: tipo de lugar `ermo` ou `perigo`.
- Lê o estado com `ensure` aplicado numa **cópia** e não grava nada.

**Clima**
- Valores: `limpo, nublado, chuva, tempestade, neblina, calor, neve`.
- Rótulos: Limpo, Nublado, Chuva, Tempestade, Neblina, Calor forte, Neve.
- Climas: `temperado, tropical, arido, frio, nenhum`.
- `climate_of`:
  1. usa `(state.get("world") or {}).get("climate")` se for válido;
  2. senão, palavras-chave no JSON do mundo (`json.dumps(world).lower()[:4000]`), nesta ordem:
     - `estação espacial|nave|space station|spaceship|bunker|subterrâne` dá `nenhum`;
     - `desert|sertão|árido|arido` dá `arido`;
     - `tropical|selva|jungle` dá `tropical`;
     - `tundra|geleira|inverno eterno|glacier` dá `frio`;
  3. senão, `temperado`.
- Pesos de `temperado` por estação (ordem: limpo, nublado, chuva, tempestade, neblina, calor, neve):

  | Estação | Pesos |
  |---|---|
  | Primavera | 4, 3, 3, 1, 1, 0, 0 |
  | Verão | 5, 2, 2, 1, 0, 3, 0 |
  | Outono | 3, 4, 3, 1, 2, 0, 0 |
  | Inverno | 2, 4, 2, 1, 2, 0, 2 |

- Os outros climas partem de `temperado`:
  - `tropical`: chuva ×2, calor ×2, neve 0;
  - `arido`: limpo ×2, calor ×3, chuva ×0.2, tempestade ×0.5, neve 0;
  - `frio`: neve ×3 no Outono e no Inverno, calor 0.
- `weather_at`:
  1. `None` quando o clima é `nenhum`;
  2. `life["weather_override"]["weather"]` quando `override["day"] == life["day"]`;
  3. senão, a base vem de `random.Random(f"{seed}:{day}")` com os pesos; com chance 0.35 (`random.Random(f"{seed}:{day}:{minute // 360}")`) troca para um vizinho.
  - Vizinhos: limpo: nublado/calor; nublado: limpo/chuva/neblina; chuva: nublado/tempestade; tempestade: chuva; neblina: nublado; calor: limpo; neve: nublado.
- `note_prose_weather`:
  - No-op com clima `nenhum`.
  - Senão, a narração define o override do dia atual:
    - `tempestade|storm|trovão|thunder` dá `tempestade`;
    - flag `rain` de `atmosphere_of` dá `chuva`;
    - flag `snow` dá `neve`.
  - Teste a palavra "meteoros" na Review Focus 5 com clima `nenhum`.

**Tipo de lugar**
- `place_kind_of` aplica regex sem diferenciar maiúsculas, primeiro no título e depois em `entry`. Vale o primeiro tipo nesta ordem:

  | Tipo | Coberto | Palavras |
  |---|---|---|
  | `comida_bebida` | True | taverna, estalagem, bar, refeitório, cantina, restaurante, tavern, inn, mess hall |
  | `moradia` | True | casa, lar, quarto, cabana, apartamento, home, house, cabin |
  | `culto` | True | templo, igreja, capela, santuário, temple, church, shrine |
  | `seguranca` | True | quartel, guarita, prisão, cadeia, delegacia, barracks, prison |
  | `poder` | True | palácio, castelo, fortaleza, trono, palace, castle, fortress |
  | `perigo` | True | masmorra, caverna, ruína, covil, dungeon, cave, ruins, lair |
  | `trabalho` | True | forja, oficina, fazenda, mina, laboratório, forge, workshop, farm, mine, lab |
  | `comercio` | False | mercado, loja, feira, bazar, market, shop |
  | `encontro` | False | praça, salão, arena, plaza, square, hall |
  | `transporte` | False | porto, cais, doca, estação, estrada, ponte, port, dock, harbor, station, road |
  | `ermo` | False | floresta, deserto, montanha, campo, selva, forest, desert, mountain, wilds |
  | `outro` | None | nenhuma das anteriores |

- `sheet["place_kind"]` e `sheet["covered"]` na ficha vencem a regex.

**Movimento**
- `crowd(kind, hour, present)`:
  - base 0 para `moradia, ermo, perigo, outro`;
  - para os outros, base 2 dentro do horário cheio e 1 fora;
  - depois soma +1 se `present ≥ 3` e +2 se `present ≥ 6`, com teto em 3;
  - devolve um de `("vazio", "pouco movimento", "movimentado", "cheio")`.
- Horário cheio `[início, fim)`:

  | Tipo | Horário |
  |---|---|
  | `comida_bebida` | 18–24 |
  | `comercio` | 8–18 |
  | `encontro` | 10–21 |
  | `transporte` | 6–19 |
  | `culto` | 7–12 |
  | `trabalho` | 7–18 |
  | `seguranca` | 0–24 |
  | `poder` | 8–18 |

**Lugar atual**
- `current_place`:
  1. o card de `sim_state["here"]["card_id"]`, se existir;
  2. senão, o card `type=location` cujo título ou gatilho aparece por último em `recent_text`;
  3. senão, `None`.

**Linha de ambiente**
- `line(env)` junta com `" · "`:
  - `"{place} ({kind legível}, coberto|aberto)"`, só se houver lugar;
  - `"{hour}h"`;
  - o rótulo do clima em minúsculas, se houver;
  - o movimento.
- Tipo legível: troque `_` por espaço e `comida_bebida` por "comida e bebida".
- Exemplo: `"Cais das Gaivotas (transporte, aberto) · 20h · chuva · pouco movimento"`.

- [ ] **Step 1: Escrever os testes que falham**

```python
import copy
import json
from pathlib import Path
from app.sim import clock, environment, state

def _sim(world=None):
    sim = state.empty(); sim["world"] = world or {}; clock.ensure(sim); return sim

def test_weather_is_stable_for_same_seed_day_and_block():
    a, b = _sim(), _sim()
    a["rng"] = {"seed": 123, "counter": 0}; b["rng"] = {"seed": 123, "counter": 0}
    assert environment.weather_at(a) == environment.weather_at(b)
    assert environment.weather_at(a) in environment.WEATHER_LABEL

def test_closed_world_has_no_weather_even_with_prose_rain():
    sim = _sim({"climate": "nenhum"})
    environment.note_prose_weather(sim, "Uma chuva de meteoros risca o vidro.")
    assert environment.weather_at(sim) is None

def test_station_world_infers_no_weather():
    assert environment.climate_of(_sim({"narrator": "Uma estação espacial em órbita"})) == "nenhum"

def test_starter_station_declares_no_climate():
    data = json.loads(Path("backend/app/starter_worlds/estacao_helio_9.json").read_text())
    assert data["climate"] == "nenhum"

def test_prose_rain_overrides_until_end_of_day():
    sim = _sim()
    environment.note_prose_weather(sim, "A chuva desaba sobre o cais.")
    assert environment.weather_at(sim) == "chuva"
    sim["life"]["day"] += 1
    twin = copy.deepcopy(sim); twin["life"].pop("weather_override", None)
    assert environment.weather_at(sim) == environment.weather_at(twin)

def test_place_kind_prefers_title_and_sheet_override():
    assert environment.place_kind_of({"title": "Taverna do Porto"}) == ("comida_bebida", True)
    assert environment.place_kind_of({"title": "Cais das Gaivotas"}) == ("transporte", False)
    assert environment.place_kind_of({"title": "Refeitório C", "sheet": '{"place_kind": "perigo"}'})[0] == "perigo"

def test_crowd_depends_on_kind_hour_and_people():
    assert environment.crowd("comida_bebida", 21, 0) == "movimentado"
    assert environment.crowd("comida_bebida", 9, 0) == "pouco movimento"
    assert environment.crowd("ermo", 12, 0) == "vazio"
    assert environment.crowd("ermo", 12, 3) == "pouco movimento"
    assert environment.crowd("comida_bebida", 21, 6) == "cheio"

def test_line_format():
    env = {"place": "Cais das Gaivotas", "place_kind": "transporte", "covered": False,
           "hour": 20, "weather_label": "Chuva", "crowd": "pouco movimento"}
    assert environment.line(env) == "Cais das Gaivotas (transporte, aberto) · 20h · chuva · pouco movimento"
    assert environment.line({"place": "", "hour": 7, "weather_label": "", "crowd": "vazio"}) == "7h · vazio"
```

- [ ] **Step 2: Rodar e ver falhar.** Rode `tests/test_sim_environment.py`. Esperado: `ModuleNotFoundError: app.sim.environment`.
- [ ] **Step 3: Implementar `environment.py` e editar o JSON da estação.** `narrator_block` devolve `"[Ambiente] " + line(env) + ". Use lugar, hora e clima como textura; não os contradiga."`, com env de `scene_env(conn, adventure, texto das 3 últimas actions, present=0)`.
- [ ] **Step 4: Rodar e ver passar.** Esperado: 8 passed. Rode também `tests/test_starter_worlds*.py`, se existir, para confirmar que o JSON continua válido.
- [ ] **Step 5: Commit**

```bash
git add backend/app/sim/environment.py backend/app/starter_worlds/estacao_helio_9.json tests/test_sim_environment.py
git commit -m "Add weather, place kinds and crowd to the world"
```

---

### Task 3: Sentimentos

**Files:**
- Create: `backend/app/npc_feelings.py`
- Test: `tests/test_npc_feelings.py`

**Interfaces:**
- Consumes: `app.db.list_cards`, `app.db.update_card(conn, adventure_id, card_id, sheet=...)` (siga a assinatura usada em `npc_life._apply_mind_item`) e `app.npc_assets.parse_sheet`.
- Produces:
  - `FEELINGS: dict[str, tuple[str, str, float]]`: tipo → (rótulo, emoção base, decaimento por dia)
  - `ANY` (sentinela)
  - `normalize(raw: dict, now: int, resolve_toward) -> dict | None`, onde `resolve_toward(name: str) -> str | None`
  - `current(feelings, now: int) -> list[dict]`
  - `merge(feelings, new_items: list[dict], now: int) -> list[dict]`
  - `dominant(feelings, now: int, *, toward=ANY) -> dict | None`
  - `base_emotion(kind: str) -> str`
  - `level(intensity: int) -> str`
  - `describe(feeling: dict, names: dict[str, str]) -> str`
  - `view(feeling: dict, names: dict[str, str]) -> dict`: devolve `{"kind", "label", "level", "toward", "toward_name"}`.
  - `read(sheet: dict) -> list[dict]`
  - `write(sheet: dict, feelings: list[dict]) -> dict`: devolve uma cópia da ficha.
  - `refresh_all(conn, adventure_id: str, now: int) -> int`
- Em `names`, a chave `"player"` vale `"você"`.

Tabela `FEELINGS` (tipo: rótulo, emoção base, decaimento por dia):

| Emoção base | Tipos |
|---|---|
| joy | alegria: Alegria, 25 · gratidao: Gratidão, 8 · orgulho: Orgulho, 10 · esperanca: Esperança, 10 · alivio: Alívio, 40 · admiracao: Admiração, 5 |
| tenderness | ternura: Ternura, 5 · paixao: Paixão, 5 |
| sadness | tristeza: Tristeza, 10 · luto: Luto, 3 · saudade: Saudade, 5 · solidao: Solidão, 10 · culpa: Culpa, 6 · vergonha: Vergonha, 8 |
| fear | medo: Medo, 15 · ansiedade: Ansiedade, 20 · desconfianca: Desconfiança, 6 |
| anger | raiva: Raiva, 20 · ressentimento: Ressentimento, 4 · ciume: Ciúme, 10 · inveja: Inveja, 6 |
| disgust | desprezo: Desprezo, 5 · nojo: Nojo, 20 |
| surprise | surpresa: Surpresa, 60 · curiosidade: Curiosidade, 30 |
| neutral | tedio: Tédio, 40 |

Regras:
- **`normalize`:**
  - `kind` é aceito pela chave ou pelo rótulo, sem diferenciar maiúsculas nem acentos (`unicodedata` NFKD sem marcas).
  - `intensity` vira int e é limitado a 1–100; se faltar, vale 50.
  - `toward` passa por `resolve_toward`; vazio dá `None`.
  - `cause` vai até 120 caracteres.
  - `since = updated = now`, e o `label` vem da tabela.
- **`current`:**
  - `intensity_now = intensity - decay * max(0, now - updated) / 1440`, arredondado.
  - Descarta itens com valor ≤ 0 e itens malformados.
  - Devolve cópias com `updated=now`, em ordem decrescente de intensidade.
- **`merge`:**
  - Aplica `current` antes.
  - Mesmo `(kind, toward)`: intensidade `min(100, max(antigo, novo) + 10)`, `cause` nova, `since` antigo.
  - Teto de 4 itens; ficam os mais fortes.
- **`level`:** ≥ 70 é "forte", ≥ 35 é "moderado", abaixo disso "leve".
- **`describe`:** `"{rótulo em minúsculas} {nível}"`, mais `" por {nome}"` quando há alvo.
- **`refresh_all`:** regrava só as fichas cujo `current(...)` mudou.

- [ ] **Step 1: Escrever os testes que falham**

```python
import json
from app import db, npc_feelings as nf

def _r(name):
    return {"você": "player", "player": "player", "nara": "card-nara"}.get(name.strip().lower())

def test_unknown_kind_is_dropped_and_intensity_clamped():
    assert nf.normalize({"kind": "inexistente"}, 0, _r) is None
    got = nf.normalize({"kind": "medo", "intensity": 400, "toward": "Nara", "cause": "x" * 300}, 10, _r)
    assert (got["intensity"], got["toward"], len(got["cause"]), got["since"], got["updated"]) == (100, "card-nara", 120, 10, 10)

def test_label_with_accent_maps_to_kind():
    assert nf.normalize({"kind": "Gratidão"}, 0, _r)["kind"] == "gratidao"
    assert nf.normalize({"kind": "ciúme"}, 0, _r)["kind"] == "ciume"

def test_same_kind_and_target_merge_and_strengthen():
    a = nf.normalize({"kind": "medo", "intensity": 40, "toward": "player"}, 0, _r)
    b = nf.normalize({"kind": "medo", "intensity": 50, "toward": "player"}, 0, _r)
    merged = nf.merge([a], [b], 0)
    assert len(merged) == 1 and merged[0]["intensity"] == 60

def test_cap_keeps_four_strongest():
    items = [nf.normalize({"kind": k, "intensity": i}, 0, _r)
             for k, i in [("medo", 10), ("raiva", 90), ("alegria", 50), ("culpa", 70), ("tedio", 30)]]
    kinds = [f["kind"] for f in nf.merge([], items, 0)]
    assert kinds == ["raiva", "culpa", "alegria", "tedio"]

def test_decay_by_kind():
    surpresa = nf.normalize({"kind": "surpresa", "intensity": 60}, 0, _r)
    luto = nf.normalize({"kind": "luto", "intensity": 80}, 0, _r)
    assert nf.current([surpresa], 1440) == []
    assert nf.current([luto], 10 * 1440)[0]["intensity"] == 50

def test_dominant_toward_player_and_describe():
    items = [nf.normalize({"kind": "ressentimento", "intensity": 75, "toward": "player"}, 0, _r),
             nf.normalize({"kind": "medo", "intensity": 90, "toward": "Nara"}, 0, _r)]
    top = nf.dominant(items, 0, toward="player")
    assert top["kind"] == "ressentimento"
    assert nf.describe(top, {"player": "você"}) == "ressentimento forte por você"
    assert nf.dominant(items, 0)["kind"] == "medo"

def test_refresh_all_rewrites_only_changed_cards(tmp_db):
    from conftest import make_adventure
    adv = make_adventure()
    with db.session() as conn:
        fresh = nf.normalize({"kind": "luto", "intensity": 80}, 0, _r)
        db.insert_card(conn, adv["id"], type="character", title="Ada", triggers=[], entry="",
                       sheet=json.dumps({"feelings": [fresh]}))
        db.insert_card(conn, adv["id"], type="character", title="Bia", triggers=[], entry="",
                       sheet=json.dumps({}))
        assert nf.refresh_all(conn, adv["id"], 2 * 1440) == 1
```

- [ ] **Step 2: Rodar e ver falhar.** Rode `tests/test_npc_feelings.py`. Esperado: `ModuleNotFoundError: app.npc_feelings`.
- [ ] **Step 3: Implementar `backend/app/npc_feelings.py`** com a tabela e as regras acima. Ajuste o `make_adventure` e o `insert_card` do teste às assinaturas de `tests/conftest.py` e `app/db.py`.
- [ ] **Step 4: Rodar e ver passar.** Esperado: 7 passed.
- [ ] **Step 5: Commit**

```bash
git add backend/app/npc_feelings.py tests/test_npc_feelings.py
git commit -m "Add mixed NPC feelings that fade over game time"
```

---

### Task 4: O relógio e o clima andam com o turno

**Files:**
- Modify: `backend/app/game_engine.py`. A mudança fica no bloco `with appending(adventure_id) as conn:` que grava a narração (hoje perto da linha 1151), no ramo `else` sem retry, logo depois de `append_action(conn, adventure_id, "continue", text)` e `canon.attach(...)`.
- Test: `tests/test_world_clock_turn.py`

**Interfaces:**
- Consumes: `clock.after_narration`, `environment.note_prose_weather`, `npc_feelings.refresh_all`, `app.sim.state.load(adventure)`, `db.set_sim_state(conn, adventure_id, sim)`, `db.list_actions`.
- Produces: `_advance_world_clock(conn, adventure_id: str, player_action: dict | None, narration: str) -> dict | None` em `game_engine`. Ele:
  - lê a aventura;
  - monta `recent_text` com as 3 actions **anteriores** à narração nova;
  - define `engine_advanced = bool(life.get("enabled")) and (player_action or {}).get("type") in ("do", "say")`;
  - chama `clock.after_narration(sim, (player_action or {}).get("type"), (player_action or {}).get("text") or "", narration, engine_advanced=...)` e depois `environment.note_prose_weather(sim, narration)`;
  - grava com `db.set_sim_state`;
  - se `crossed_midnight`, chama `npc_feelings.refresh_all(conn, adventure_id, info["now"])`;
  - qualquer exceção é logada como warning e o turno segue.
  - Não roda no retry.

- [ ] **Step 1: Escrever os testes que falham.** Siga o padrão de turno em stream de `tests/test_game_engine.py`: `conftest.make_llm_transport(tokens=[...])`, ação do jogador e consumo dos eventos. Os testes:
  - `test_turn_advances_clock_and_follows_prose`:
    - a abertura é "O sol brilha sobre o cais pela manhã.", que dá `minute` inicial 540;
    - o jogador faz `do` "Espero no cais", que soma 60 e leva a 600;
    - a narração é "Ao anoitecer, o cais esvazia.";
    - assert: `sim_state["life"]["minute"] == 1200` e `world_on is True`.
  - `test_first_turn_of_bare_adventure_creates_clock`: aventura sem `sim_state` e sem cards de local; o turno termina e `sim_state["life"]["day"] == 1`.
  - `test_retry_does_not_advance_clock_again`: guarda `life` depois do turno, faz retry com outra narração sem marca de tempo e confere `life["minute"]` igual.
  - `test_undo_restores_clock`: guarda `before = adventure["sim_state"].get("life")` antes do turno, joga o turno, chama `game_engine.handle_undo(...)` (siga o uso em `tests/test_game_engine.py`) e confere `adventure["sim_state"].get("life") == before`.
  - `test_prose_rain_sets_weather_for_the_day`: a narração "A chuva desaba." resulta em `environment.weather_at(state.load(adventure)) == "chuva"`.
- [ ] **Step 2: Rodar e ver falhar.** Esperado: `KeyError 'life'`, ou minuto diferente de 1200.
- [ ] **Step 3: Implementar `_advance_world_clock` e chamá-lo no ponto indicado.**
- [ ] **Step 4: Rodar e ver passar.** Rode o arquivo novo e depois `tests/test_game_engine.py tests/test_sim_life.py tests/test_sim_routes.py`. Esperado: tudo verde.
- [ ] **Step 5: Commit**

```bash
git add backend/app/game_engine.py tests/test_world_clock_turn.py
git commit -m "Advance the world clock and weather with each narrated turn"
```

---

### Task 5: Passe da mente: só quem está na cena, devolvendo sentimentos

**Files:**
- Modify: `backend/app/npc_life.py`: `_MIND_SYSTEM`, `run_mind` e `_apply_mind_item`.
- Test: `tests/test_npc_life.py`

**Interfaces:**
- Consumes:
  - `npc_bonds.characters_in_text(cards, text)`;
  - `npc_feelings.normalize`, `merge`, `read`, `write`, `FEELINGS`;
  - `clock.ensure`, `clock.now`;
  - `app.sim.state.load`.
- Produces:
  - `_apply_mind_item(conn, adventure_id, card, item, *, day, now: int, resolve_toward)`: assinatura nova; as chamadas existentes passam `now` e `resolve_toward`.
  - Saída da mente com o campo novo `feelings`: lista de `{"kind", "intensity", "toward", "cause"}`, até 3 por personagem.

Mudanças:
- **`run_mind`:**
  - Depois de montar `passage`, mantém só os cards de `npc_bonds.characters_in_text(cards, passage[-1200:])`, preservando `_can_act`.
  - Sem ninguém, devolve `{"updated": 0}` **sem** chamar a IA.
  - `now` sai de `clock.now(...)` sobre `copy.deepcopy(state.load(adventure))` com `clock.ensure` aplicado (só leitura).
  - `resolve_toward(name)`:
    - `"player"`, `"jogador"`, `"você"`, `"you"` ou o título do card com `player_username` dão `"player"`;
    - senão, `_match_card(fresh, name)` dá o `id`;
    - senão, `None`.
- **`_MIND_SYSTEM`:**
  - Acrescente ao formato o campo `"feelings": [{"kind": "one of: <lista de FEELINGS separada por vírgula>", "intensity": 1-100, "toward": "player, another character's canonical name, or empty", "cause": "short reason, at most 120 characters"}]`.
  - Acrescente a regra: `"Up to 3 feelings per character, only what the passage supports. Mixed feelings are expected (fear and desire toward the same person)."`.
  - Monte a lista a partir de `FEELINGS` para não duplicar.
- **`_apply_mind_item`:** grava `npc_feelings.write(sheet, npc_feelings.merge(npc_feelings.read(sheet), [normalizados não-None], now))` na mesma escrita que já faz.

- [ ] **Step 1: Escrever os testes que falham** (no padrão de `test_run_mind_stores_memory_mood_and_trust_and_keeps_humor`, com `monkeypatch.setattr("app.llm_client.chat_completion", fake)`):
  - `test_run_mind_only_sends_characters_in_the_latest_passage`:
    - cards Ada e Bruno; o trecho cita só Ada;
    - o fake captura `messages`;
    - assert: `"Bruno" not in messages[1]["content"]` e `"Ada" in messages[1]["content"]`.
  - `test_run_mind_skips_llm_when_nobody_is_present`:
    - o trecho não cita ninguém;
    - o fake levanta `AssertionError` se for chamado;
    - assert: `run_mind(...) == {"updated": 0}`.
  - `test_run_mind_stores_feelings_with_target`:
    - o fake devolve, para Ada, `feelings=[{"kind": "ressentimento", "intensity": 70, "toward": "player", "cause": "foi enganada"}, {"kind": "inexistente", "intensity": 50}]`;
    - assert: a ficha de Ada tem exatamente 1 item, com `kind == "ressentimento"`, `toward == "player"` e `intensity == 70`.
- [ ] **Step 2: Rodar e ver falhar.** Rode `tests/test_npc_life.py`. Esperado: os 3 novos falham.
- [ ] **Step 3: Implementar.**
- [ ] **Step 4: Rodar e ver passar.** O arquivo inteiro, incluindo os testes antigos, tem que passar. Se um teste antigo não citar o card no trecho, cite-o no trecho do teste: o comportamento novo é o pedido.
- [ ] **Step 5: Commit**

```bash
git add backend/app/npc_life.py tests/test_npc_life.py
git commit -m "Mind pass only reads who is in the scene and records feelings"
```

---

### Task 6: Postura por pontuação e regra de combate

**Files:**
- Modify: `backend/app/npc_bonds.py` (`STANCES`, `_WANTS`, `stance_of`, novas funções)
- Modify: `backend/app/sim/combat.py` (`stance_aggressors`)
- Test: `tests/test_npc_bonds.py`, `tests/test_sim_combat.py`

**Interfaces:**
- Consumes: `npc_feelings.current`, `npc_feelings.read`, `clock.now`.
- Produces:
  - `STANCES = ("help", "resist", "negotiate", "flirt", "avoid", "flee", "attack")`
  - `_WANTS["negotiate"] = "bargain with the player for something in return"`
  - `_WANTS["avoid"] = "keep their distance from the player without fleeing"`
  - `_legacy_stance(bonds, *, obedience="") -> str`: o corpo atual de `stance_of`, sem mudança.
  - `stance_scores(bonds, *, feelings=(), env=None) -> dict[str, float]`
  - `stance_of(bonds, *, obedience="", feelings=(), env=None, rng=None) -> str`
  - `attack_intent(bonds, *, feelings=(), obedience="") -> bool`
  - `allies_present(card: dict, present: list[dict]) -> bool`
- `env` usa os `flags` de `environment.scene_env`, mais `"allies_present": bool`.
- `feelings` chega já passado por `current`. Só contam os itens com `toward == "player"`.

**Pontuação**, para cada postura:

```
score = 1.2 se for _legacy_stance(bonds)
      + 0.5 × termo contínuo de vínculo, limitado a [-0.5, 0.5]
      + Σ peso_sentimento × intensidade/100
      + Σ peso_ambiente
```

Por que esses números:
- Com entradas neutras, a postura antiga fica com pelo menos 0.7 e as outras com no máximo 0.5, então o resultado é o de hoje (o teste de grade abaixo prova).
- Um sentimento forte consegue virar a postura: gratidão 90 tira um NPC de `resist` e o leva para `help`.

Termos contínuos de vínculo:

| Postura | Termo |
|---|---|
| help | (trust + relationship − 100)/100 |
| resist | (distrust − 50)/100 |
| negotiate | 0.2 + (trust − 40)/200 |
| flirt | (desire − 50)/100 |
| avoid | (fear − 40)/100 |
| flee | (fear − boldness)/100 |
| attack | (boldness − trust − 30)/150 se relationship ≤ 50; senão −0.5 |

Peso de cada sentimento por postura:

| Sentimento | Pesos |
|---|---|
| gratidao | help 1.5 |
| admiracao | help 1.0, flirt 0.3 |
| ternura | help 1.2, flirt 0.5 |
| paixao | flirt 2.0 |
| alegria | help 0.5 |
| esperanca | negotiate 0.6, help 0.4 |
| medo | flee 1.4, avoid 1.0, attack −0.8 |
| ansiedade | avoid 1.0 |
| desconfianca | resist 0.8, negotiate 0.6, avoid 0.4 |
| raiva | attack 1.8, resist 0.3 |
| ressentimento | resist 0.8, attack 1.0, help −0.8 |
| ciume | resist 0.8, attack 0.6 |
| inveja | negotiate 0.6, resist 0.6 |
| desprezo | resist 1.0, avoid 0.6 |
| nojo | avoid 1.2 |
| culpa | help 0.8, avoid 0.6 |
| vergonha | avoid 1.4 |
| curiosidade | negotiate 0.6, help 0.3 |

Peso de cada flag de ambiente:

| Flag | Pesos |
|---|---|
| public | attack −0.8, negotiate 0.3 |
| guards | attack −1.0, resist 0.3, flee −0.2 |
| allies_present | attack 0.4, resist 0.3, flee −0.5 |
| night | flee 0.2, attack 0.2 |
| wild | attack 0.3, flee 0.3 |

Escolha da postura:
- `stance_of` com `obedience == "obedient_compelled"` devolve `"help"`.
- Com `rng`, soma `rng.uniform(-0.15, 0.15)` a cada postura.
- Vence o maior `score`; no empate, vale a ordem de `STANCES`.

Regra de combate em `attack_intent`, que ignora ambiente e ruído:
- `obedient_compelled` dá False.
- Calcula `stance_scores(bonds, feelings=feelings)`.
- Só dá True se todas as condições valerem:
  - `attack` é o maior score;
  - `attack` vence o segundo por pelo menos 0.3;
  - `_legacy_stance(bonds) == "attack"`, **ou** existe `raiva` ou `ressentimento` com alvo no jogador e intensidade ≥ 60.

`allies_present(card, present)`: True se a ficha do card tiver `relations[outro_id]["affinity"] >= 60` para algum outro card em `present`.

`combat.stance_aggressors`:
- Troca a checagem `stance_of(...) != "attack"` por `not attack_intent(bonds, feelings=npc_feelings.current(npc_feelings.read(sheet), clock.now(state) if isinstance(state.get("life"), dict) else 0), obedience=...)`.

- [ ] **Step 1: Escrever os testes que falham.** `test_stance_follows_the_numbers` fica como está e tem que continuar passando.

```python
import itertools, random
from app import npc_bonds as nb, npc_feelings as nf

def _f(kind, intensity, toward="player"):
    return nf.normalize({"kind": kind, "intensity": intensity, "toward": toward}, 0, lambda n: n)

def test_neutral_inputs_reproduce_legacy_stance():
    for trust, fear, boldness, rel, distrust, desire in itertools.product((10, 40, 70), repeat=6):
        b = {"trust": trust, "fear": fear, "boldness": boldness, "relationship": rel,
             "distrust": distrust, "desire": desire}
        assert nb.stance_of(b) == nb._legacy_stance(b)

def test_gratitude_turns_resistance_into_help():
    b = dict(nb.DEFAULTS)
    assert nb._legacy_stance(b) == "resist"
    assert nb.stance_of(b, feelings=[_f("gratidao", 90)]) == "help"

def test_strong_fear_prefers_avoid_or_flee():
    b = dict(nb.DEFAULTS, fear=50)
    assert nb.stance_of(b, feelings=[_f("medo", 80)]) in ("avoid", "flee")

def test_guards_and_crowd_hold_back_an_attack():
    b = dict(nb.DEFAULTS, trust=10, boldness=80, relationship=20)
    assert nb._legacy_stance(b) == "attack"
    env = {"public": True, "guards": True, "night": False, "wild": False, "allies_present": False}
    assert nb.stance_of(b, env=env) != "attack"

def test_noise_never_starts_combat():
    b = dict(nb.DEFAULTS, trust=30, boldness=58, relationship=40)
    feelings = [_f("raiva", 50)]
    assert nb.attack_intent(b, feelings=feelings) is False
    for seed in range(50):
        nb.stance_of(b, feelings=feelings, rng=random.Random(seed))  # pode variar; não importa
    assert nb.attack_intent(b, feelings=feelings) is False

def test_real_anger_can_start_combat():
    hostile = dict(nb.DEFAULTS, trust=20, boldness=70, relationship=30)
    assert nb.attack_intent(hostile) is True
    wary = dict(nb.DEFAULTS, trust=30, boldness=60, relationship=40)
    assert nb.attack_intent(wary, feelings=[_f("raiva", 90), _f("ressentimento", 90)]) is True

def test_obedient_never_attacks():
    hostile = dict(nb.DEFAULTS, trust=20, boldness=70, relationship=30)
    assert nb.attack_intent(hostile, obedience="obedient_compelled") is False
```

  Em `tests/test_sim_combat.py`, acrescente `test_mild_anger_does_not_engage_a_wary_npc`, no padrão dos testes de `stance_aggressors` que já existem:
  - um card com vínculos de postura antiga `resist` e `feelings=[raiva 40 por player]` na ficha;
  - assert: `stance_aggressors(...) == []`.
- [ ] **Step 2: Rodar e ver falhar.** Rode `tests/test_npc_bonds.py tests/test_sim_combat.py`. Esperado: `AttributeError: _legacy_stance`.
- [ ] **Step 3: Implementar em `npc_bonds.py` e trocar a checagem em `combat.py`.**
- [ ] **Step 4: Rodar e ver passar.** Rode também `tests/test_scene.py tests/test_npc_gate.py`, que usam `stance_of`. Esperado: tudo verde.
- [ ] **Step 5: Commit**

```bash
git add backend/app/npc_bonds.py backend/app/sim/combat.py tests/test_npc_bonds.py tests/test_sim_combat.py
git commit -m "Score NPC stances from bonds, feelings and surroundings"
```

---

### Task 7: Emoção visível, cena e momento do NPC

**Files:**
- Modify: `backend/app/scene.py` (`_cast_moods`, `sync_scene`)
- Modify: `backend/app/npc_bonds.py` (`emotions_for_cards`, `_moment_line`, `format_moment`, `moment_for`)
- Test: `tests/test_scene.py`, `tests/test_npc_bonds.py`

**Interfaces:**
- Consumes:
  - `npc_feelings.current`, `read`, `dominant`, `base_emotion`, `view`, `describe`;
  - `environment.scene_env`;
  - `npc_bonds.stance_of`, `allies_present`;
  - `clock.now`, `clock.ensure` (sobre cópia).
- Produces:
  - Payload de `sync_scene` com a chave nova `environment`: `{"clock", "hour", "weather", "weather_label", "place_kind", "covered", "crowd"}`.
  - Cada membro do `cast` com a chave nova `feeling`: `npc_feelings.view(dominante)` ou `None`.
  - `stance` agora vem de `stance_of(bonds, obedience=..., feelings=current, env={**env["flags"], "allies_present": allies_present(card, cast_cards)})`.
  - `_moment_line(card, emotion, stages=None, *, feelings=(), env=None, names=None) -> str`: acrescenta `"; feels {describe(dominante)}"` quando há sentimento dominante.

Precedência da emoção visível (só acrescenta um degrau; o resto da ordem fica igual):
- `scene._cast_moods`: emoção registrada não-neutra → atribuição pela prosa → **`base_emotion` do sentimento dominante com intensidade ≥ 35** → valor registrado.
- `npc_bonds.emotions_for_cards`: `life.mood` → prosa → **sentimento dominante ≥ 35** → `emotion_from_bonds`.
- Em `names`, `"player"` vale `"você"`; os outros alvos usam os títulos dos cards.

- [ ] **Step 1: Escrever os testes que falham:**
  - `test_scene_cast_carries_dominant_feeling_and_environment` (`tests/test_scene.py`, no padrão dos testes de `sync_scene`):
    - card Tomás com `feelings` (ressentimento 75 por player) e um trecho que o cita;
    - assert: `cast[0]["feeling"]["label"] == "Ressentimento"`, `cast[0]["feeling"]["toward_name"] == "você"` e `"hour" in payload["environment"]`.
  - `test_emotion_falls_back_to_strongest_feeling` (`tests/test_npc_bonds.py`):
    - card com `feelings` (medo 80) e sem `life.mood`, num texto que não atribui emoção;
    - assert: `emotions_for_cards([...], texto)[id] == "fear"`.
  - `test_moment_line_mentions_feeling`:
    - `_moment_line(card, "anger", feelings=[ressentimento 75 por player], names={"player": "você"})`;
    - assert: contém `"feels ressentimento forte por você"`.
- [ ] **Step 2: Rodar e ver falhar.**
- [ ] **Step 3: Implementar.** Em `sync_scene`:
  - `present=len(cast_cards)`;
  - `recent_text` é o mesmo texto que a função já usa para o elenco;
  - `now` é calculado uma vez.
- [ ] **Step 4: Rodar e ver passar.** Rode `tests/test_scene.py tests/test_npc_bonds.py tests/test_voice*.py`. Esperado: tudo verde.
- [ ] **Step 5: Commit**

```bash
git add backend/app/scene.py backend/app/npc_bonds.py tests/test_scene.py tests/test_npc_bonds.py
git commit -m "Let feelings and surroundings shape faces, stance and NPC moments"
```

---

### Task 8: O narrador e o mestre leem o ambiente

**Files:**
- Modify: `backend/app/context_builder.py` (em `build_context`, perto da chamada de `state.render_block` na linha ~822)
- Modify: `backend/app/npc_gate.py` (`_payload` e `_SYSTEM`)
- Test: `tests/test_context_builder.py`, `tests/test_npc_gate.py`

**Interfaces:**
- Consumes: `environment.narrator_block`, `environment.scene_env`, `environment.line`, `npc_feelings.dominant`, `describe`.
- Produces:
  - **No `build_context`:** `block = "\n".join(p for p in (environment.narrator_block(conn, adventure, actions), state.render_block(...)) if p)`. O resultado entra no mesmo `volatile_parts`, com o mesmo orçamento `budgets["player_state"]`.
  - **No payload do mestre:** a chave nova `payload["surroundings"]` é uma lista de no máximo 4 strings:
    - `[environment.line(env)]`;
    - mais até 3 linhas `"{nome}: {describe(dominante)}"` dos presentes que têm sentimento.
  - **No `_SYSTEM`**, uma regra nova (texto exato): `"- \`surroundings\` gives place, hour, weather, crowd and each present person's strongest feeling. Let them shape reactions (witnesses, guards, darkness, fear). Do not quote them."`
  - O schema de resposta não muda.

- [ ] **Step 1: Escrever os testes que falham:**
  - `test_narrator_sees_environment_line_without_rules`:
    - aventura sem pacote e sem life;
    - assert: o contexto montado contém `"[Ambiente]"` e `"h · "`.
  - `test_gate_payload_has_at_most_four_surrounding_lines`:
    - 4 NPCs presentes, todos com sentimento;
    - assert: `len(payload["surroundings"]) == 4` e `payload["surroundings"][0]` termina com o movimento.
  - `test_gate_reply_schema_is_unchanged`:
    - compare as chaves do schema de resposta antes e depois. Use o objeto de schema que `_call` monta; se ele não for acessível, compare `set(_normalize_payload(...).keys())` com o conjunto atual.
- [ ] **Step 2: Rodar e ver falhar.**
- [ ] **Step 3: Implementar.**
- [ ] **Step 4: Rodar e ver passar.** Rode `tests/test_context_builder.py tests/test_npc_gate.py tests/test_game_engine.py`. Esperado: tudo verde. Se um teste antigo comparar o contexto completo byte a byte, atualize o esperado com a linha `[Ambiente]`.
- [ ] **Step 5: Commit**

```bash
git add backend/app/context_builder.py backend/app/npc_gate.py tests/test_context_builder.py tests/test_npc_gate.py
git commit -m "Narrator and adjudicator read place, hour, weather and feelings"
```

---

### Task 9: Interface (barra da cena, rostos, aba NPCs)

**Files:**
- Create: `frontend/src/components/sceneEnvView.js`
- Create: `frontend/tests/sceneEnvView.test.js`
- Modify:
  - `frontend/src/components/drawer/npcBondView.js` (`STANCE_LABEL`)
  - `frontend/src/components/SceneBackdrop.jsx` (importar `STANCE_LABEL` de `npcBondView.js` no lugar da cópia local; repassar `environment` e `feeling`)
  - `frontend/src/components/MiniHud.jsx` (linha de hora e clima sob o lugar; dica do rosto)
  - `frontend/src/components/drawer/NpcsTab.jsx` (caixa "Estado", linhas ~675–689)

**Interfaces:**
- Consumes:
  - o payload da cena da Tarefa 7: `environment` e `cast[].feeling`;
  - a ficha com `feelings[]` (cada item tem `label`, `intensity`, `toward`).
- Produces:
  - `environmentLabel(env) -> string`
  - `feelingText(feeling) -> string`: recebe o `view` do backend `{label, level, toward_name}`.
  - `feelingsGlance(sheet, nameById) -> Array<{label, level, towardName, text}>`: até 3 itens, do mais forte para o mais fraco; ignora itens malformados.
  - `level`: ≥ 70 é forte, ≥ 35 moderado, abaixo disso leve; é o mesmo corte do backend.
  - `STANCE_LABEL` ganha `negotiate: 'negocia'` e `avoid: 'evita'`.
  - `onSceneChange` passa a enviar `environment: scene.environment || null` e, em cada membro do cast, `feeling: feelingText(npc.feeling)`.

Textos:
- `environmentLabel({hour: 20, weather_label: 'Chuva'})` dá `'20h · chuva'`.
- Na MiniHud, sob o título do lugar fica `environmentLabel(scene.environment)`, junto com "pintando a cena…" quando for o caso (separador `" · "`).
- A dica do rosto passa a ser `"{nome} ({postura}) · {feeling}"`, com as partes vazias omitidas.
- Na aba NPCs, uma linha `"Sente: " + textos.join('; ')` quando há sentimentos.

- [ ] **Step 1: Escrever os testes que falham**

```js
import assert from 'node:assert/strict'
import test from 'node:test'
import { environmentLabel, feelingText, feelingsGlance } from '../src/components/sceneEnvView.js'
import { STANCE_LABEL } from '../src/components/drawer/npcBondView.js'

test('hora e clima da cena em texto curto', () => {
  assert.equal(environmentLabel({ hour: 20, weather_label: 'Chuva' }), '20h · chuva')
  assert.equal(environmentLabel({ hour: 7, weather_label: '' }), '7h')
  assert.equal(environmentLabel(null), '')
})

test('sentimento dominante vira frase', () => {
  assert.equal(feelingText({ label: 'Ressentimento', level: 'forte', toward_name: 'você' }), 'ressentimento forte por você')
  assert.equal(feelingText({ label: 'Tédio', level: 'leve', toward_name: '' }), 'tédio leve')
  assert.equal(feelingText(null), '')
})

test('ficha mostra os três sentimentos mais fortes e ignora lixo', () => {
  const sheet = { feelings: [
    { label: 'Medo', intensity: 20, toward: 'player' },
    { label: 'Raiva', intensity: 90, toward: 'c2' },
    'lixo',
    { label: 'Culpa', intensity: 60, toward: null },
    { label: 'Alegria', intensity: 40, toward: 'player' },
  ] }
  const got = feelingsGlance(sheet, { c2: 'Nara' })
  assert.deepEqual(got.map((f) => f.text), ['raiva forte por Nara', 'culpa moderado', 'alegria moderado por você'])
})

test('posturas novas têm rótulo', () => {
  assert.equal(STANCE_LABEL.negotiate, 'negocia')
  assert.equal(STANCE_LABEL.avoid, 'evita')
})
```

- [ ] **Step 2: Rodar e ver falhar.** Em `frontend/`, rode `node --test tests/sceneEnvView.test.js`. Esperado: erro de import.
- [ ] **Step 3: Implementar o helper e ligar SceneBackdrop, MiniHud e NpcsTab.** Siga o estilo atual: texto solto, colorido e sem caixinhas.
- [ ] **Step 4: Rodar tudo.** Em `frontend/`, `node --test tests/*.test.js` (esperado: sem falhas) e `npm run build` (esperado: `built in`).
- [ ] **Step 5: Conferir a tela.** Suba o servidor de QA local (`backend/.venv/bin/python <scratchpad>/qa/mundo.py /mnt/DEV/Projeto/aidungeon-local`, rodado de `backend/`, porta 19228) e tire as capturas com `node tela.cjs v5` e `node menu.cjs` no `<scratchpad>/qa`. Esperado:
  - "sem erros" e "ok largura" em 1440 e 390;
  - o lugar com "Xh · clima" embaixo, na barra da cena.
- [ ] **Step 6: Commit**

```bash
git add frontend/src/components/sceneEnvView.js frontend/tests/sceneEnvView.test.js frontend/src/components/drawer/npcBondView.js frontend/src/components/SceneBackdrop.jsx frontend/src/components/MiniHud.jsx frontend/src/components/drawer/NpcsTab.jsx
git commit -m "Show hour, weather and NPC feelings in the scene bar and NPC tab"
```

---

### Task 10: Verificação completa e publicação

**Files:** nenhum novo.

- [ ] **Step 1: Suíte inteira do backend** (comando das Global Constraints). Esperado: 0 failed. A suíte tinha 1978 testes; o total novo deve ser maior.
- [ ] **Step 2: Frontend.** Em `frontend/`, `node --test tests/*.test.js` e `npm run build`. Esperado: 0 falhas e build ok.
- [ ] **Step 3: Medir o custo da IA.** Numa aventura de teste com o transporte falso que conta chamadas (`conftest.make_llm_transport(capture=lista)`), confira:
  - mesmo número de chamadas por turno que antes da fase;
  - mente com menos personagens.
  Registre os números na mensagem final.
- [ ] **Step 4: Push.** `git push origin main` e `git push ssh://caio@vm.groupabz.com/home/caio/aidungeon.git main`.
- [ ] **Step 5: Checar antes de publicar.**
  - Rode `colab_state.py` (no scratchpad) na VM. Esperado: `state` "off" ou sem sessão sendo criada.
  - Confira o journal de `aidungeon` dos últimos 15 minutos. Esperado: sem turnos do dono.
  - Se o dono estiver jogando, pare e avise.
- [ ] **Step 6: Deploy em teste e depois em produção, com `--frontend`** (comando na memória `vm-deploy-without-sudo`). Esperado: "OK" no smoke e "deploy de <sha> em staging ok" e depois "em main ok".
- [ ] **Step 7: Prova real em teste.**
  - Na aventura sintética do staging (`41c17c7bf1ed43a08754d2a31bd75e61`), jogue um turno que termine com "Ao anoitecer…".
  - Esperado:
    - `sim_state.life.minute` em 1200 ou mais;
    - a cena traz `environment`;
    - depois do passe da mente, Marina ou Bruno com `feelings` na ficha.
