# Motor de mundo, parte 2: personagem, grupo, viagem e fim de jogo

Continua o [motor de mundo](2026-12-02-motor-de-mundo-design.md). Mesmo contrato:
cada frente é um módulo em `backend/app/sim/` que lê e grava a sua parte de
`sim_state`, com padrões do motor por baixo de uma seção opcional do JSON do
mundo (`world.py`). O turno chama as frentes sempre na mesma ordem.

## F6. Nível único com recompensas (`sim/progress.py`)

Antes havia dois níveis que não se falavam: a ficha ganhava 5 XP por turno
(`progression.py`) e o actor do motor ganhava XP por inimigo morto. Agora:

- Com actor no motor, ele é a única fonte de nível e XP. O XP por turno da ficha
  deixa de rodar; o contexto do narrador e o mapa leem o nível do actor.
- XP vem de inimigo morto, teste de perícia, missão concluída (`quest_xp`) e
  local descoberto (`discovery_xp`).
- Curva: a tabela `xp_levels` do pack d20; sem ela, a curva do mundo
  (`first_level_xp` + `extra_xp_per_level` a cada nível, Voyage).
- Cada nível dá: vida (d20, como antes), pontos de atributo a cada
  `attribute_every` níveis, escolha de traço a cada `trait_every` níveis,
  máximo dos recursos (`gain_per_level`) e título por marco (`titles`).
- O jogador gasta os pontos na aba Regras.

Seção do mundo: `level_progression`.

## F7. Equipamento e recursos (`sim/gear.py`)

- Catálogo de itens: `gear` do pack (armaduras e escudo no d20) por baixo de
  `items` do mundo. Item tem `slot`, `bonuses` e, se arma, `dice`.
- Espaços: `item_settings.slots`, padrão arma, armadura, escudo, cabeça e 2 acessórios.
  Equipar num espaço cheio devolve o anterior à mochila.
- Bônus: `armor` (CA), `attack`, `damage`, `attribute`, `skill`, `resource_max`.
  No d100 cada ponto vale 5 pontos percentuais.
- Os bônus de equipamento e traços ficam somados em `actor["mods"]`,
  recalculados no começo de cada turno e depois de cada mudança.
- Recursos do mundo (`resources`, ex. Mana): valor inicial, máximo, recarga
  por turno, recuperação no descanso e ganho por nível. Ficam em
  `actor["resources"]`, onde os gatilhos já sabem ler.

## F8. Traços, classes e poderes com recarga (`sim/traits.py`)

- Traço: categoria (raça, origem, classe), modificadores de atributo, perícia,
  recurso, bônus, itens iniciais e poderes concedidos.
- Poder: bônus na rolagem, recarga em turnos, custo em recurso, cura opcional,
  requisito de nível ou traço.
- O classificador de intenção recebe os poderes disponíveis e diz qual a ação
  usa. Pronto: soma o bônus, gasta o custo, começa a recarga. Recarregando:
  a ação rola sem o bônus e o narrador sabe disso.
- Sem traços no mundo, o pack d20 traz quatro classes padrão.

## F9. Companheiros (`sim/party.py`)

- Um NPC entra no grupo pela aba Regras ou por gatilho (`party_add`).
- Em combate cada companheiro ataca um inimigo engajado antes dos inimigos
  agirem; os inimigos escolhem entre jogador e companheiros.
- Companheiro tem vida própria, cai a 0 e se recupera no descanso.

## F10. Viagem com distância, encontros e descoberta (`sim/travel.py`)

- Locais com `coordinates` mostram a distância em km no mapa.
- Cada viagem pode trazer um encontro (`location_settings.encounter_chance`):
  da lista `encounters` do mundo, filtrada pela região, ou uma instrução
  genérica ao narrador. Encontro hostil com pack vira inimigo engajado.
- Local visitado pela primeira vez dá `discovery_xp`.

## F11. Morte e fim de jogo (`sim/ending.py`)

- `death.permadeath`: cair a 0 PV encerra a aventura como derrota. Sem morte
  permanente, o narrador recebe `death.instructions` (padrão: nocaute).
- Efeito de gatilho `end_game` com `result` win, lose ou end. O narrador
  recebe a instrução de `end_game.<result>` naquele turno.
- Aventura encerrada recusa novas ações até o dono reabrir.

## Gatilhos novos

- Fatos: `level`, `party`, `ended`.
- Efeitos: `xp`, `item`, `resource`, `party_add`, `party_remove`, `end_game`.
- Efeitos que mexem no personagem valem para o actor do jogador que disparou
  o gatilho.
