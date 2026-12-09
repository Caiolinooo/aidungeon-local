# Turno no estilo Voyage: barra da cena e efeitos do turno (contrato)

Data: 2026-12-09. Pedido do dono: o jogo não lembra o Voyage nem na tela nem no
motor. Fontes públicas (help.voyage.io, "Understanding the game screen" e "Your
first game"): no topo ficam o local e os NPCs próximos, no meio a narrativa,
embaixo a barra de ação, e há botões Personagem, Diário, Mapa e Chat. Uma ação
ou uma viagem consome um turno; o progresso fica salvo e o jogo continua de onde parou.

O motor (`backend/app/sim/`, specs motor-de-mundo 1 e 2) já resolve cada turno
com 8 faixas de desfecho, XP, itens, missões, facções, grupo e fim de jogo.
Hoje a tela mostra isso só como texto miúdo ("Resolução do sistema"). Esta
entrega dá a esse ciclo uma forma visível: a barra da cena no topo mostra o
estado persistente, e cada ação ganha um cartão com o desfecho e os efeitos.

## Backend

### 1. `resolution.effects` e `resolution.turn` (por turno)

O payload de resolução que já chega no SSE `rules_roll`, no `done.rules` e em
`action.rules` do histórico ganha duas chaves:

```json
{
  "turn": 12,
  "outcome": {"tier": "success", "name": "Sucesso", "success": true, "kind": "skill", "rank": 5, "ladder": 8},
  "effects": [
    {"kind": "hp", "tone": "bad", "label": "-4 PV", "delta": -4, "detail": "11/15"},
    {"kind": "xp", "tone": "good", "label": "+25 XP", "delta": 25},
    {"kind": "level", "tone": "good", "label": "Nível 3", "detail": "Aventureiro"},
    {"kind": "gold", "tone": "good", "label": "+10 Ouro", "delta": 10},
    {"kind": "item_gained", "tone": "good", "label": "Espada curta", "delta": 1},
    {"kind": "item_lost", "tone": "bad", "label": "Poção de cura", "delta": -1},
    {"kind": "quest_started", "tone": "info", "label": "O farol apagado", "ref": {"type": "quest", "id": "q1"}},
    {"kind": "quest_progress", "tone": "info", "label": "O farol apagado", "detail": "2/3", "ref": {"type": "quest", "id": "q1"}},
    {"kind": "quest_done", "tone": "good", "label": "O farol apagado", "ref": {"type": "quest", "id": "q1"}},
    {"kind": "quest_failed", "tone": "bad", "label": "O farol apagado", "ref": {"type": "quest", "id": "q1"}},
    {"kind": "faction", "tone": "good", "label": "Guarda da Costa", "delta": 10, "detail": "Neutra → Amistosa", "ref": {"type": "faction", "id": "guarda"}},
    {"kind": "foe_engaged", "tone": "bad", "label": "Bandido"},
    {"kind": "foe_defeated", "tone": "good", "label": "Bandido"},
    {"kind": "foe_fled", "tone": "neutral", "label": "Bandido"},
    {"kind": "foe_surrendered", "tone": "good", "label": "Bandido"},
    {"kind": "party_join", "tone": "good", "label": "Lia"},
    {"kind": "party_leave", "tone": "bad", "label": "Lia"},
    {"kind": "location", "tone": "info", "label": "Porto Velho", "detail": "novo local", "ref": {"type": "location", "id": "card-id"}},
    {"kind": "skill_level", "tone": "good", "label": "Furtividade", "detail": "nível 2"},
    {"kind": "resource", "tone": "neutral", "label": "-3 Mana", "delta": -3},
    {"kind": "arc_revealed", "tone": "info", "label": "Segredo revelado", "detail": "texto já revelado"},
    {"kind": "event_started", "tone": "info", "label": "Tempestade"},
    {"kind": "down", "tone": "bad", "label": "Caído"},
    {"kind": "ended", "tone": "good|bad|neutral", "label": "Vitória|Derrota|Fim"}
  ]
}
```

- `kind` é fechado (lista acima). A UI ignora `kind` que não conhece.
- `label` já vem em pt-BR e curto (até 60 caracteres); `detail` é opcional
  (até 80). `delta` é inteiro quando existir. `tone` ∈ good, bad, neutral, info.
- `outcome.rank` (1–8, `impossible`=1 … `critical_success`=8) e
  `outcome.ladder` (=8) permitem desenhar a escala. `outcome` continua `null`
  quando não houve teste.
- Calculado em `backend/app/sim/effects.py` comparando o estado antes e depois
  do turno. Só o personagem de quem agiu (mais o mundo: missões, facções,
  inimigos, grupo, arcos, eventos, fim).
- Informação oculta nunca entra: missões `hidden`/`planned`, gatilhos, flags,
  segredos não revelados, eventos que não estão `active`/`completed`, texto do
  bloco do narrador. Mesmo recorte que `quests.public_quests(owner=False)` e
  `story.public`.
- Ações antigas: se `effects` não estiver gravado, o histórico calcula a partir
  das fotos `before/after` já salvas em `rules_json` (as fotos continuam fora da API).

### 2. `GET /api/adventures/{id}/sim/hud` (barra da cena)

A mesma autorização de `GET /sim` (`_visible_adventure`). Resposta leve, pensada
para ser relida a cada turno:

```json
{
  "engine": true,
  "turn": 12,
  "mode": {"id": "standard", "name": "Padrão"},
  "actor": {"name": "Ana", "hp": 11, "hp_max": 15, "down": false,
            "level": 3, "xp": 340, "next_xp": 600, "title": "Aventureira",
            "gold": 42, "currency": "Ouro", "points": {"attribute": 0, "trait": 0}},
  "here": {"card_id": "abc", "title": "Porto Velho", "region": "Costa"},
  "quest": {"id": "q1", "title": "O farol apagado", "status": "accepted",
            "progress": {"value": 2, "target": 3}},
  "quests_open": 2,
  "party": [{"key": "c1", "name": "Lia", "hp": 8, "hp_max": 10}],
  "foes": [{"name": "Bandido", "hp": 3, "hp_max": 9}],
  "ended": null
}
```

- `engine=false` quando a aventura não tem pack, nem Modo Vida, nem mundo com
  gatilhos/eventos/arcos/facções. A barra mostra só local, NPCs e atalhos.
  Isso preserva o modo livre e o modo história.
- `actor` é `null` sem personagem no motor. `quest` é a primeira `accepted`,
  senão a primeira `available`, senão `null`. `foes` só traz inimigos vivos
  e engajados.

## Frontend (subagente de UI)

- Barra da cena (no lugar visual do `MiniHud`): PV, nível/XP, ouro, combate e
  missão ativa primeiro (cabem no celular), depois turno e local. Os NPCs próximos
  ficam só nos retratos do `SceneBackdrop` logo abaixo, para não repetir o elenco, com atalhos Personagem, Diário
  (missões) e Mapa para telas que já existem. Mantém os chips atuais do perfil
  (`_hud`, dor, condições). No celular fica numa linha rolável com alvos de toque ≥ 44 px.
- Cartão do turno sob a ação do jogador: selo do desfecho com a escala de 8
  faixas e os chips de `effects`. O texto atual da "Resolução do sistema"
  (passos, notas, alertas de qualidade) continua disponível num detalhe recolhível.
- A barra relê `/sim/hud` ao montar, após `rules_roll`/`done` e após desfazer/refazer.
- Sem motor (`engine=false`, sem `rules`), nada muda no feed do modo livre e do modo história.
