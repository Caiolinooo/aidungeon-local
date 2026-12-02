# Motor de mundo: 5 frentes inspiradas no Voyage

Data: 2026-12-02. Pedido do dono: "quero tudo implementado", em 5 frentes
distintas que conversam entre si. Referência: a documentação pública do JSON
de mundo do Voyage (voyagewiki.pages.dev, V33) e o wiki da Latitude.

## Por quê

O dono acha o sistema de escolhas do Voyage mais completo: cada ação cai numa
escala de desfechos com instrução própria ao narrador, NPCs agem sozinhos em
combate, gatilhos disparam eventos e missões, há arcos com segredos, facções,
estágios de relação, habilidades que se aprendem com o uso e modos de jogo.
Nosso motor (`backend/app/sim/`) já tem metade disso. Este trabalho fecha o
resto sem trocar a arquitetura.

## Decisões já tomadas

- Valores padrão fixos no motor. Cada cenário pode sobrescrever por um JSON
  de mundo (frente 5). Telas de edição completas ficam para depois; nesta
  rodada o editor é um campo JSON com validação.
- Tudo mora em `adventures.sim_state` (JSON). As frentes não chamam umas às
  outras diretamente: leem e escrevem chaves conhecidas do estado e o motor do
  turno (`sim/engine.py`) as chama em ordem fixa.
- Uma frente por vez, testes na VM, deploy em staging ao fim de cada uma.
  Produção só com o ok do dono.

## Não-objetivos

- Não copiar conteúdo do Voyage nem acessar a API logada deles.
- Nenhuma chamada nova ao modelo obrigatória. A única chamada nova (táticas
  de NPC com LLM) é opcional e desligada por padrão: a VM já leva ~30 s por
  turno com raciocínio ligado.
- Não reescrever d20/d100: a escala de desfechos se apoia no que eles já
  calculam.

## Contrato comum (`sim_state`)

| Chave | Dono | Lida por |
|---|---|---|
| `last_outcome` `{tier, name, success, kind}` | F1 | gatilhos (F2), XP de perícia (F4) |
| `turn` (inteiro, +1 por ação do/say) | engine | eventos (F2), gatilhos |
| `flags` `{nome: valor}` | F2 | gatilhos |
| `story_queue` `[texto]` (instruções de uma vez) | F2 | bloco do turno |
| `events` `{id: {...def, status, turns_done}}` | F2 | bloco do turno |
| `arcs` `{id: {...def, status, revealed}}` | F2 | bloco do mundo |
| `foes[*].engaged/fled/surrendered` | F3 | regras, bloco |
| `factions` `{id: {name, rep, members}}` | F4 | gatilhos, bloco |
| `actors[*].skill_levels` `{perícia: {level, xp}}` | F4 | regras (bônus) |
| `mode` (id do modo) | F5 | regras (multiplicador), bloco |
| `world` (cópia do JSON de mundo do cenário) | F5 | todas, via `sim/world.py` |

`sim/world.py` é a única porta para configuração: `settings(sim)` devolve o
JSON de mundo mesclado sobre os padrões do motor. Cada frente lê sua seção
dali (`success_levels`, `relationship_stages`, `factions`, `events`, `arcs`,
`game_modes`, `skill_settings`, `ai_instructions`).

## Ordem do turno (`sim/engine.run_turn`)

1. `turn += 1`
2. Classificação da ação (já existe)
3. Regras resolvem e gravam `last_outcome` (F1)
4. NPCs engajados agem (F3)
5. XP de perícia e facções reagem ao resultado (F4)
6. Gatilhos avaliam e aplicam efeitos (F2)
7. Eventos narrativos avançam (F2)
8. Bloco do turno = resolução + instrução da faixa + instruções de uma vez
   + evento em curso + modo de jogo

O passo 1, 6 e 7 rodam mesmo sem pack de regras, desde que o mundo tenha
eventos, arcos, gatilhos ou facções.

## Frente 1 — Escala de desfechos

Oito faixas fixas, em ordem: `impossible`, `critical_failure`, `failure`,
`mixed`, `basic_success`, `success`, `great_success`, `critical_success`.
Sucesso a partir de `mixed` (objetivo alcançado com custo).

- d20 perícia: 20 natural crítico, 1 natural falha crítica; margem (total − CD)
  ≥10 grande sucesso, ≥5 sucesso, ≥0 sucesso básico, −1 a −3 misto, ≤−10
  falha crítica, resto falha.
- d100 perícia: CRÍTICO, EXTREMO, DIFÍCIL e SUCESSO viram crítico, grande,
  sucesso e básico; FALHA até alvo+10 vira misto; DESASTRE vira falha
  crítica.
- Ataques: errar é falha (1 natural: falha crítica), acertar é básico ou
  sucesso pela margem, crítico é crítico. Ataque não tem misto, para não
  contradizer o dano.
- `impossible`: quando a ação não pode acontecer (recusa do motor).
- Cada faixa tem nome em pt-BR e uma instrução ao narrador. O mundo pode
  trocar nomes e instruções, não a ordem.

## Frente 2 — Gatilhos, eventos narrativos e arcos

- Gatilhos ganham `recurring`, condições novas (`outcome`, `turn`, `flag`,
  `quest`, `faction`, `stage`, `event`) e efeitos novos (`story`,
  `event_start`, `quest_add`, `flag`, `faction`, `arc_reveal`,
  `arc_status`). O efeito de missão atual continua igual.
- Evento narrativo: `{id, title, beats, target_turns, on_complete}`. Ativo,
  injeta "evento em curso, turno k de N" no bloco; ao fim aplica
  `on_complete` (mesmos efeitos dos gatilhos).
- Arco: `{id, title, theme, premise, conclusion, min_quests, secrets}`.
  Segredos não revelados vão ao narrador como "não revele ainda"; revelados
  viram fato. Arco conclui quando `min_quests` missões ligadas a ele
  (`quest.arc_id`) terminam.

## Frente 3 — NPCs agem em combate

- Um inimigo fica engajado por 2 turnos quando é atacado e revida (`hostile`), ou quando um NPC em cena está
  com postura `attack` (`npc_bonds.stance_of`).
- Por turno de combate, cada inimigo engajado e vivo age pelo porte: fraco 1,
  normal 1, forte 2, chefe 3 ações (1 e 1 mantêm o pack d20 equilibrado).
- Política determinística: com PV ≤ 25 %, fraco foge, normal se rende com
  50 % de chance; chefe nunca. Dano e vida já escalados pelo modo (F5).
- Opcional (caixa na aba Sim ou `sim.npc_tactics_llm`, padrão desligado): uma chamada ao modelo
  escolhe táticas variadas no lugar da política; falha volta à política.
- Substitui o contra-ataque único atual.

## Frente 4 — Facções, estágios de relação, perícias aprendidas

- Facções `{id, name, description, rep (−100..100), members}`; estágios de
  reputação hostil/desconfiada/neutra/amistosa/aliada. Matar um membro custa
  −20. Gatilhos mudam reputação. O bloco do mundo lista as facções.
- Estágios de relação: `relationship` do vínculo (0–100) vira um nome
  (padrão: Inimigo, Hostil, Desconfiado, Conhecido, Amigo, Próximo, Íntimo).
  Aparece na linha do NPC em cena e numa condição de gatilho.
- Perícias aprendidas: usar perícia em teste dá XP pela faixa (pequeno a
  enorme). Nível sobe a 100 + 40×nível. Bônus no teste: d20 +nível (teto 5),
  d100 +5×nível. Perícia nova tem 10 % de chance de ser aprendida no primeiro
  uso. Cada nível de perícia dá 5 XP de personagem.

## Frente 5 — Modos de jogo e JSON de mundo

- Modos padrão: Padrão (médio), História (fácil), Brutal (difícil). Cada um
  com instruções ao narrador e dificuldade; multiplicadores do Voyage
  (vida 0,5–1,5; dano 0,7–1,3) aplicados ao criar inimigos.
- Coluna `scenarios.world_config` (JSON). Ao criar aventura, copiado para
  `sim_state.world`, e facções, arcos, gatilhos e missões iniciais são
  instalados no estado.
- `sim/world.py`: padrões, mescla e validação. Rotas: GET/PUT do JSON do
  cenário, POST de validação, PUT do modo da aventura.
- Interface: campo JSON com validar/importar/exportar no editor de cenário;
  seletor de modo e listas de facções, arcos e eventos na aba Sim.

## Deixado para quem constrói

Nomes exatos de funções, textos das instruções padrão, layout da aba Sim.
