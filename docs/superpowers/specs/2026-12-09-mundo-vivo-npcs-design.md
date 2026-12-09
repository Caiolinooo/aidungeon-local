# Mundo vivo: NPCs com sentimentos, desejos e vida própria (design)

Data: 2026-12-09. Status: aprovado pelo dono em 2026-12-09.

## 1. Intenção

O dono quer que escolhas, ações e reações pesem de verdade, e que os NPCs
pareçam pessoas: sentimentos variados e misturados, desejos que viram ação,
vida que continua quando o jogador não está olhando. Tudo deve depender mais
do **ambiente** (lugar, hora, clima), das **pessoas ao redor** e da
**história** já contada. Pedido literal: "Melhora tudo isso. Inclui mais
sentimentos, mais desdobramentos, deixa mais dinâmico e mais flexível."

Correções do dono sobre a primeira versão:
- "Todos podem morrer, inclusive meu personagem (mas pode haver loopholes:
  como por exemplo ser imortal, ter um anel de imortalidade, poção da
  imortalidade, ser um deus e por aí vai)."
- "Todos devem ser afetados, inclusive fome e sede pode matar. (Claro pode
  haver loopholes, exemplo, vampiro só sente sede de sangue, um deus não
  precisa necessariamente se alimentar.)"

Ele escolheu a opção C (simulação total, estilo RimWorld) se der para rodar
leve; senão, a B. Este design é a C feita leve: o núcleo da simulação é
código comum, sem IA; a IA só entra nas bordas, em lote.

## 2. Objetivos, não-objetivos, anti-objetivos

**Objetivos**
- Sentimentos ricos: vários ao mesmo tempo, com intensidade, alvo e causa,
  que somem com o tempo.
- Postura diante do jogador calculada por pontuação (vínculos, sentimentos,
  personalidade, ambiente), e não por limites fixos.
- Todo NPC vivo com lugar real (cards de local do mundo), rotina, necessidades,
  desejos e relações com os outros NPCs, que sobem e descem.
- NPCs interagem entre si fora de cena: conversam, brigam, se apaixonam,
  fazem negócios, espalham boatos.
- Desejos avançam e se resolvem (ou frustram), gerando acontecimentos.
- O jogador fica sabendo do que aconteceu por testemunho, boato ou notícia.
- O narrador e o mestre (adjudicador) leem ambiente, sentimentos, desejos e
  o que cada NPC presente estava fazendo.
- Custo de IA por turno igual ou menor que hoje.
- Necessidades (incluindo sede, nova) valem para todos, jogador incluído, e
  fome e sede podem matar.
- Todos podem morrer, jogador incluído. As exceções vêm da natureza do
  personagem, de itens, de efeitos e de poderes (imortal, anel, poção, deus,
  vampiro que só tem sede de sangue).

**Não-objetivos**
- Não troca o narrador nem o adjudicador; eles ganham contexto.
- Não simula combate fora de cena em detalhe (uma briga é um evento com
  resultado, não rodadas de d20).
- Não gera imagens nem vozes novas por causa da simulação.
- Não muda o motor de regras (d20/d100), missões ou facções além do que está
  escrito aqui.

**Anti-objetivos** (se acontecer, falhou, mesmo funcionando)
- O mundo contradiz a história: NPC morto na simulação e vivo na prosa, ou
  NPC "teleportado" para longe no meio de uma cena.
- O turno fica mais lento ou mais caro.
- A interface vira uma parede de números.
- Notícias triviais em excesso ("Fulano comeu pão").
- Morte sem aviso: fome e sede só matam depois de avisos claros e tempo para
  reagir.
- Exceção ignorada: imortal morrendo à toa, deus com fome, vampiro saciado
  com pão.
- Os textos prontos da simulação descrevem sexo; romance fica em paixão e
  namoro, o resto é com o narrador e as regras de conteúdo que já existem.

## 3. Restrições

- VM de produção tem ~0,5 GiB de RAM livre: nenhum modelo residente novo.
- Produção usa modelo na nuvem (Nous) para os papéis de IA: cada chamada
  custa dinheiro e tempo.
- O estado da aventura é um JSON em SQLite (`adventures.sim_state`): limitar
  tamanho (eventos, sentimentos por NPC).
- Turno, `runtime.run_tick` e catch-up já escrevem `sim_state` sob o lock e a
  lease existentes; a simulação nova usa os mesmos caminhos.
- Interface em português. Testes locais com rede isolada (`unshare -r -n`).
  Deploy com `--frontend`.

## 4. Abordagens consideradas

| | Como funciona | Troca |
|---|---|---|
| A. O mundo reage | Só a cena fica mais rica (sentimentos, ambiente). Fora de cena quase nada muda. | Barato e seguro, mas o mundo não anda sem o jogador. |
| B. Planejador por IA | Uma chamada de IA por "dia" decide o que cada NPC fez. | Prosa boa, mas custo cresce com o número de NPCs; difícil manter números coerentes; resultados variam com o modelo. |
| **C leve (escolhida)** | Núcleo determinístico, sem IA, roda todo NPC a cada hora do jogo (estilo The Sims/RimWorld). IA só extrai o perfil de cada NPC uma vez e escreve a crônica do dia em lote. | Mais código para escrever; em troca, custo quase zero por hora simulada, resultado reproduzível e testável. |

Descartadas:
- **JEV para simular**: o JEV (`app/jev.py`, `Jev-Style-0.8B-Decision-v3`)
  só escolhe entre 4 respostas fixas (aceita, negocia, recusa, age por conta)
  para um NPC diante de uma ação do jogador, roda em CPU com 6 threads por
  chamada e não gera eventos. Continua onde está.
- **Modelo pequeno novo na VM**: não cabe na memória.
- **Uma chamada de IA por NPC por dia** (o `tick_day` atual): é o que mais
  cresce com o mundo e vai ser substituído.

## 5. Como funciona hoje (ponto de partida)

- `app/sim/life.py`: relógio, 6 necessidades, rotina por profissão com lugares
  genéricos, `relations` NPC↔NPC só sobem (+2 quando juntos). Só roda com o
  Modo Vida ligado **e** com o motor de mecânicas ativo (`sim/engine.py`,
  `mechanics = bool(pack_id or life_on)`).
- `app/sim/runtime.py`: tempo automático (velocidades 1/4/20), ticks
  idempotentes, catch-up de até 24 h quando o jogador volta.
- `app/npc_gate.py`: adjudicador, uma chamada de IA por Ação/Fala; devolve
  decisão, reações por NPC, iniciativa e `relation_updates` (com o jogador e
  entre NPCs: `trust`, `fear`, `affinity`, gravados na ficha via
  `progression.update_relation`).
- `app/npc_bonds.py`: 6 números do vínculo com o jogador; `stance_of` e
  `emotion_from_bonds` com limites fixos; 5 posturas.
- `app/voice_emotion.py`: 8 emoções base usadas por voz e retrato.
- `app/npc_life.py`: `run_mind` depois do turno (manda **todos** os NPCs vivos);
  `tick_day` a cada 5 turnos com Modo Vida desligado (uma chamada por NPC,
  cega para lugar, pessoas e história, proibida de mudar algo).
- `app/world_map.py`: locais são cards `type=location` com links.
- `app/sim/rng.py`: RNG com seed por aventura e contador.

## 6. Desenho

### 6.1 O ciclo

```
história (turno) ──► simulação: o que o turno muda em sentimentos, desejos,
      ▲              relações, lugar de quem estava na cena
      │
      │              simulação roda as horas que passaram (todos os NPCs):
      │              necessidades, ações por utilidade, encontros, desejos,
      │              eventos, boatos
      │
      └── narrador e mestre leem: ambiente, quem está aqui e por quê,
          o que sentem, o que querem, boatos que o jogador ouviu
```

**A história sempre vence.** Se a prosa põe um NPC na cena, a simulação o
coloca no lugar do jogador e o "prende" ali enquanto ele estiver na cena. Se a
prosa mata, fere ou prende alguém, a simulação obedece.

### 6.2 Onde fica cada dado

- **Perfil** (muda pouco): na ficha do card, chave `life_profile`:
  `traits`, `desires` iniciais, `home`, `work`, `nature` (6.9),
  `source_hash` (hash da ficha, inventário, efeitos e poderes usados na
  extração, para saber quando refazer). O personagem do jogador também tem
  `life_profile` (sem `home`/`work` obrigatórios).
- **Estado vivo** (muda o tempo todo): em `sim_state["life"]`.
  - `world_on`: liga a vida do mundo (novo; padrão ligado; o JSON do mundo
    pode desligar em `life.enabled: false`).
  - `enabled`: deixa de ser um interruptor do jogador; necessidades valem para
    todos (o mundo pode desligar em `survival.enabled: false`).
  - `npcs[card_id]`: `needs`, `deprivation` (horas em zero por necessidade),
    `place` (id do card de local ou `""`), `activity`, `reason`,
    `desires[]`, `pinned_until`, `asleep`.
  - O jogador continua em `sim_state["actors"][key]`, com `needs` e
    `deprivation` também.
  - `weather`: estado atual e próxima troca.
  - `events[]`: últimos 300 acontecimentos (os mais antigos saem).
  - `known[]`: ids de eventos que o jogador conhece, com "visto" ou não.
- **Sentimentos**: na ficha (`feelings`), porque mestre, mente, cena e aba
  NPCs já leem a ficha. Cada item guarda `updated` (minuto absoluto do jogo)
  e o decaimento é calculado na leitura, então a simulação não precisa
  regravar fichas a cada hora; uma passada por dia do jogo regrava os que
  mudaram.
- **Relações NPC↔NPC**: um lugar só, a ficha (`progression.update_relation`,
  chaves `trust`, `fear`, `affinity`). O `life.relations` antigo migra para lá
  e deixa de ser usado.

### 6.3 Personalidade

Sete traços de 0 a 100, extraídos uma vez da ficha (personalidade, objetivos,
hábitos, gostos): **sociável, corajoso, empático, ambicioso, impulsivo, leal,
curioso**. Sem perfil ainda, todos valem 50 e a simulação funciona do mesmo
jeito. Os traços pesam na escolha de ações, nos encontros e na postura.

### 6.4 Sentimentos

Cada NPC tem até 4 sentimentos ativos:
`{kind, intensity 1–100, toward (card_id | "player" | null), cause (≤120
caracteres), since_day}`.

Vocabulário inicial (quem constrói pode ajustar), cada um ligado a uma
emoção base para voz e retrato:

| Base | Sentimentos |
|---|---|
| joy | alegria, gratidão, orgulho, esperança, alívio, admiração |
| tenderness | ternura, paixão |
| sadness | tristeza, luto, saudade, solidão, culpa, vergonha |
| fear | medo, ansiedade, desconfiança |
| anger | raiva, ressentimento, ciúme, inveja |
| disgust | desprezo, nojo |
| surprise | surpresa, curiosidade |
| neutral | tédio |

Regras:
- Mesmo `kind` e mesmo `toward`: funde (fica a maior intensidade, mais um
  reforço); acima de 4, sai o mais fraco.
- Decaimento por dia do jogo, por tipo (luto e ressentimento lentos, surpresa
  e alegria rápidos).
- O sentimento mais forte define a emoção base quando a prosa da cena não
  declara uma (mantém a precedência atual de `voice_emotion`).
- Fontes: reações do adjudicador e passe da mente (campo novo `feelings`, na
  mesma chamada), eventos da simulação (insulto vira ressentimento, presente
  vira gratidão, morte de amigo vira luto), necessidades baixas (cansaço vira
  irritação, solidão), ambiente (tempestade e lugar perigoso dão ansiedade a
  quem é pouco corajoso).

### 6.5 Postura diante do jogador

Sete posturas: as 5 de hoje (ajudar, resistir, flertar, fugir, atacar) mais
**negociar** e **evitar** (mantém distância sem fugir). Cada postura recebe
uma pontuação somando:
- vínculos (a intuição de `stance_of` vira pesos, não cortes);
- sentimentos com alvo no jogador (gratidão puxa ajudar; medo puxa fugir ou
  evitar; ressentimento puxa resistir ou atacar; paixão puxa flertar);
- traços (corajoso tira peso de fugir; ambicioso puxa negociar; empático puxa
  ajudar; impulsivo aumenta a variação);
- ambiente: em casa ou no trabalho, mais ousadia; lugar público com guardas
  ou testemunhas, menos ataque; aliados presentes (afinidade ≥ 60), mais
  ousadia; noite ou lugar ermo, mais variação;
- um pouco de ruído com a seed da aventura.

`obedient_compelled` continua forçando ajudar. A postura chega ao
adjudicador como sugestão, como hoje.

**Postura e combate.** Hoje, em aventuras com pacote de regras,
`combat.stance_aggressors` transforma em inimigo engajado todo NPC da cena com
postura `attack`, antes de qualquer IA. A pontuação nova substitui `stance_of`
em todo lugar (combate, `scene.py`, `npcBondView.js`), mas o combate só começa
sozinho se `attack` vencer a segunda postura por uma margem clara **sem
contar o ruído**, e o NPC tiver raiva ou ressentimento forte contra o jogador
(ou vínculos já no nível que hoje dispara ataque). Ruído e ambiente podem
mudar a fala e a reação, nunca iniciar uma briga sozinhos.

### 6.6 Ambiente

- **Hora e estação**: já existem no relógio.
- **Clima**: um por aventura, sorteado com a seed por dia e estação, trocando
  no máximo a cada 6 horas (limpo, nublado, chuva, tempestade, neblina,
  calor forte, neve só em clima frio). Chave opcional nova no JSON do mundo:
  `climate` (`temperado`, `tropical`, `arido`, `frio` ou `nenhum`). `nenhum`
  desliga o clima (estação espacial, bunker, mundo todo coberto). Sem a chave,
  o clima é deduzido do mundo: palavras-chave do cenário e, quando houver, a
  mesma chamada de perfil (6.12) devolve o clima; na dúvida, `temperado`. O
  mundo inicial `estacao_helio_9.json` ganha `climate: "nenhum"`. Se a prosa
  fala do clima (o regex de `world_facts` já reconhece), a história vence até
  o fim do dia.
- **Tipo de lugar**: cada card de local recebe `place_kind` numa lista
  genérica, que serve para qualquer cenário: moradia, comida e bebida,
  comércio, culto, segurança, trabalho, encontro, transporte, ermo, perigo,
  poder, outro. Também recebe se é coberto ou aberto. Uma estação espacial
  tem "refeitório" (comida e bebida) e "doca" (transporte), não taverna e
  porto. A atribuição sai das palavras-chave do card (pt e en) e o dono pode
  corrigir na ficha. As rotinas de profissão (6.8) apontam para esses tipos,
  não para nomes medievais.
- **Movimento**: quantas pessoas a simulação colocou no lugar, mais uma base
  pelo tipo e pela hora (mercado cheio de dia, vazio de noite).
- Efeitos: chuva e tempestade levam NPCs para lugares cobertos; frio e calor
  mexem em energia e fome; lugar perigoso aumenta medo e chance de
  ferimento; movimento alto significa testemunhas (pesa na postura e espalha
  boatos).

### 6.7 Lugares reais

Na extração do perfil, a IA escolhe `home` e `work` entre os cards de local
que existem (ou nenhum). Sem isso: profissão → tipo de lugar parecido; depois,
o último lugar onde a história mostrou o NPC. Mundo sem nenhum card de local
continua com os nomes genéricos de hoje. Locais criados depois pela crônica
entram na próxima atribuição.

### 6.8 Núcleo da simulação (sem IA)

Roda por fatias de até 1 hora (o laço de `life.advance` continua), para cada
NPC acordado:

1. **Necessidades**: as taxas de hoje mais os efeitos do ambiente.
2. **Escolha de ação por utilidade** entre: suprir necessidade, trabalhar
   (agenda), buscar um desejo, procurar alguém (afinidade, paixão,
   saudade), evitar alguém (medo, ressentimento), dormir em casa à noite.
   Utilidade = urgência + traços + sentimentos + agenda + clima + ruído
   pequeno. A ação define `activity` e `place`.
3. **Encontros**: pares no mesmo lugar têm chance de interagir (pesa
   sociável e movimento). O tipo depende de relação, sentimentos, traços e
   desejos: conversa, ajuda, fofoca, negócio, flerte, discussão,
   reconciliação, romance (os dois com afinidade alta e paixão), briga (rara:
   raiva ou ressentimento alto, confiança baixa, impulsivo). O resultado mexe
   nas relações dos dois lados (sobe **ou desce**), cria sentimentos e pode
   avançar desejos.
4. **Desejos**: até 3 por NPC:
   `{kind, target, intensity, progress 0–100, origin, since_day}`.
   Tipos: riqueza, status, amor, vingança, segurança, conhecimento, fé,
   liberdade, proteger alguém, fama, pertencer.
   Ações que servem ao desejo avançam o `progress`. Em 100, vira evento de
   desejo realizado (alegria, orgulho). Bloqueado muitas vezes, vira
   frustração (raiva, tristeza) e pode trocar de desejo. Eventos criam
   desejos: humilhado ou atacado vira vingança (ou medo, se pouco corajoso);
   amigo morto vira luto e talvez vingança contra quem matou, se souber;
   romance vira amor; sem dinheiro vira riqueza.
5. **Eventos**: o que tem importância ≥ 2 (de 1 a 5) vira registro:
   `{id, day, minute, place, actors, kind, importance, text, witnesses,
   known_by, public}`. O `text` sai de modelos de frase em português, sem IA.
   Os de importância ≥ 3 também viram memória do NPC (tabela
   `npc_memories`, que o mestre e a mente já leem).
6. **Boatos**: na fofoca, quem conhece um evento pode passá-lo adiante
   (chance pela importância). O jogador fica sabendo se viu, se está num
   lugar onde alguém que sabe está presente (taverna e mercado espalham
   mais), ou se o evento é público com importância ≥ 4.

RNG: usa `app/sim/rng.py` com a seed da aventura, para o mesmo estado dar o
mesmo resultado (os ticks já são idempotentes).

Tamanho: até 40 NPCs simulados em detalhe (os mais recentes na história e os
de maior vínculo com o jogador); o resto fica "dormente" (só decai
sentimentos). Meta: menos de 50 ms por hora de jogo com 40 NPCs na VM.

### 6.9 Corpo, morte e exceções

**Necessidades para todos.** Jogador e NPCs: fome, **sede** (nova), energia,
higiene, social, diversão, bexiga. A atividade nova "beber" entra no
classificador de intenção (`sim/intent.py`, `ACTIVITIES`) e na estimativa das
aventuras sem regras (comer, beber, dormir detectados na ação e na narração).

**Estágios e avisos.** Cada necessidade tem estágios (ok, leve, forte,
crítico). Fome, sede e energia em zero começam a contar privação:
- sede: fraqueza depois de ~1 dia sem beber; risco de morte a partir de
  ~3 dias;
- fome: fraqueza depois de ~3 dias, depois desnutrição; risco de morte a
  partir de ~3 semanas;
- energia: em zero desmaia (já existe); dias sem dormir trazem alucinação e
  colapso, mas não matam sozinhos.

Fraqueza e desnutrição viram condições do corpo (`body_state`) com
penalidade nos testes. O jogador vê o estágio na barra da cena e no cartão do
turno bem antes de qualquer risco. O narrador recebe o estágio quando não
está ok. Os números ficam na seção nova `survival` do JSON do mundo (taxas,
dias até a morte, `enabled`).

**Escassez.** Comer e beber dependem do ambiente: é preciso ter comida ou
água ao alcance (lugar de comida e bebida, casa, rio, item de comida no
inventário) e dinheiro quando é comprado. O mundo ou uma região pode ter
`scarcity` (fartura, normal, escassez, fome). Em escassez, NPC pobre passa
fome, mendiga ou rouba, e isso vira evento e desejo.

**Natureza: as exceções.** Cada personagem, jogador e NPC, tem `nature`:

```
nature = {
  needs: {fome: "normal" | "none" | {"replaced_by": "sangue"}, sede: ..., ...},
  death: "mortal" | "immortal" | "revives",
  revive: {"source": "poção da imortalidade", "uses": 1} | null,
  weaknesses: ["estaca no coração", "luz do sol"],
  sources: ["ficha: vampiro", "item: anel de imortalidade"],
}
```

Quatro fontes se somam:
- **ficha** (raça, espécie, classe, condição): vampiro (sem fome nem sede
  comuns, sede de sangue, fraco à luz do sol e à estaca), deus (sem
  necessidades, imortal), morto-vivo, androide (energia vira bateria),
  fantasma etc.;
- **itens** no inventário ou equipados (`sim/gear.py`): o anel de
  imortalidade vale enquanto está no dedo;
- **efeitos ativos** (`consequences.py`): poção bebida, maldição, bênção, com
  duração quando houver;
- **poderes e traços** (`sim/traits.py`) e **regras do mundo** (o pacote ou o
  JSON do mundo podem declarar espécies).

A chamada de perfil (6.12) monta `nature` a partir disso e refaz quando a
ficha, o inventário, os efeitos ou os poderes mudam. Sem IA, palavras-chave
cobrem os casos comuns. Necessidade substituída usa a mesma mecânica com
outra fonte: o vampiro só mata a sede com sangue, e caçar vira ação e desejo.

**Checagem de morte.** Toda causa letal (PV a 0, privação letal, evento da
simulação, golpe narrado) passa por uma função só:
1. a causa bate com uma fraqueza: morre, mesmo sendo imortal;
2. `immortal`: não morre; o narrador recebe "não pode morrer: <fonte>" e
   narra a sobrevivência (regenera, levanta, o corpo se recompõe), com custo
   quando fizer sentido;
3. `revives` com uso sobrando: gasta o uso (o item some, o efeito acaba) e
   volta;
4. senão, morre.

NPC morto ganha `status: dead`, memória nos próximos e uma notícia.
Ressurreição continua exigindo prosa explícita
(`death_rules.resurrection_established`).

**Morte do jogador.** Passa a ser real por padrão, inclusive em aventuras sem
pacote de regras (hoje o padrão é nocaute, `ending.DEFAULT_DEATH`). Mundos
que declaram `death.permadeath: false` com uma volta própria mantêm essa
volta, porque ela é a exceção daquele mundo. É o caso dos três mundos
iniciais: a Beata, a cápsula médica e a Ordem do Poço. O que acontece depois
da morte está na seção 11.

**Mortes fora de cena.** Qualquer NPC pode morrer, sempre com causa: briga,
lugar perigoso, doença, fome, sede, velhice. Quem está na cena só morre pela
história, não pela simulação. Morte de NPC de missão mexe na missão
(desdobramento). A chave `life.offscreen_deaths` do mundo (ligada por
padrão) desliga.

### 6.10 História alimentando a simulação

Sem chamada nova e sem deixar o turno mais lento:
- **Adjudicador**: roda antes da narração e o turno espera por ele, então a
  resposta dele **não cresce**. Ganha só as 7 posturas e, na entrada, até 4
  linhas curtas de contexto (6.11). As `relation_updates` entre NPCs continuam
  e agora valem para a simulação.
- **Passe da mente** (`run_mind`): roda depois do turno, sem o jogador
  esperar. Passa a mandar só quem está na cena ou é citado no trecho (hoje vai
  todo mundo) e é ele que devolve `feelings` e `desire_update` (novo, avanço,
  abandono).
- **Crônica** (já existe): mortes, ferimentos e prisões entram na simulação
  na hora. Quem testemunhou (elenco da cena) passa a saber.
- **Presença**: o elenco da cena prende o lugar dos NPCs (6.1).

### 6.11 Simulação alimentando a história

O bloco de vida que o narrador lê (`state.render`, `life.render`) ganha o que
está abaixo, com teto de linhas. O adjudicador recebe uma versão resumida de
no máximo 4 linhas (ambiente, e sentimento dominante e desejo de cada
presente):
- ambiente: `Cais das Gaivotas (porto, aberto) · 20h · chuva · movimento
  baixo`;
- quem a simulação pôs neste lugar e o que estava fazendo ("Tomás está aqui
  bebendo sozinho; ressentido com Nara");
- sentimento dominante, desejo principal e relações entre os presentes;
- até 2 boatos novos que o jogador ouviria aqui.

A simulação **não** obriga ninguém a entrar na cena: ela diz ao narrador quem
está por perto, e o narrador decide.

### 6.12 Onde a IA entra (e o custo)

| Chamada | Quando | Antes | Depois |
|---|---|---|---|
| Perfil do personagem (traços, desejos, casa, trabalho, natureza) | 1 vez por personagem (e quando ficha, inventário, efeitos ou poderes mudam), em lote de até 6, job em segundo plano | não existia | ~1 por personagem, mais as mudanças |
| Crônica do dia | quando um ou mais dias do jogo passam **durante a partida** e houve evento importante; até 8 eventos viram frases e até 3 NPCs escrevem reflexão | `tick_day`: 1 por NPC a cada 5 turnos | no máximo 1 por turno, mesmo se o turno pular vários dias |
| Mente pós-turno | todo turno, depois da resposta | todos os NPCs vivos | só os da cena, com sentimentos e desejos |
| Adjudicador | todo turno, antes da resposta | igual | mesma resposta, até 4 linhas a mais de entrada |

Dias que passam com o tempo automático e sem ninguém jogando (o worker de
`sim/runtime.py` continua sem IA) ficam com o texto dos modelos de frase; não
geram chamada paga.

Sem IA disponível, perfil usa traços 50 e desejos por palavras-chave, e a
crônica usa o texto dos modelos de frase. Nova função de modelo **"Vida do
mundo"** (papel `life`) nas configurações; sem configuração, usa o modelo da
crônica. Assim o dono pode apontar para o Qwen local da VM e não pagar nada.

### 6.13 Tempo

- O relógio do mundo e a simulação rodam em **toda** aventura, com ou sem
  pacote de regras. Com regras, os minutos vêm do classificador de intenção
  (como hoje). Sem regras, uma estimativa simples: Fala 5 min, Ação 15 min,
  Continuar 10 min; dormir, viajar e esperar detectados no texto pulam horas.
- **A prosa manda na hora.** Depois de cada resposta, marcas de tempo na
  narração ("ao amanhecer", "horas depois", "à meia-noite", noite e dia que
  `scene.py` já reconhece) adiantam o relógio até a hora que o texto diz.
  O relógio nunca volta. O narrador recebe a hora atual no bloco de vida para
  não contradizê-la.
- **Aventuras antigas** começam o relógio pela hora que a narração recente
  sugere (noite, manhã…), não às 8h do dia 1.
- **Ausência do jogador não move o tempo.** Quem fica dias sem jogar
  reencontra o mundo na mesma hora do jogo: avançar no meio de uma cena
  contradiz a história. O catch-up de hoje só vale para o tempo automático
  ligado, como já é.
- Tempo automático (tempo real) continua opcional no Diário.

### 6.14 Interface

- **Barra da cena**: ao lado do lugar, hora e clima pequenos
  ("20h · chuva"). O anel do rosto do NPC usa a emoção base do sentimento
  dominante; a dica mostra "Tomás · ressentido com você". No lado do estado,
  as necessidades do jogador que não estão ok ("Com sede", "Faminto" em
  vermelho quando crítico) e, quando houver, a exceção ativa ("Imortal: anel").
- **Cartão do turno**: avisos de corpo ("Você está desidratando: 1 dia sem
  beber") e exceções usadas ("O anel de imortalidade te trouxe de volta").
- **Aba NPCs**, por NPC: "Agora: no Mercado, negociando"; até 3 sentimentos
  em texto colorido com intensidade e alvo; desejo principal com barra de
  progresso; até 3 relações com outros NPCs em palavras (ama, confia, teme,
  odeia, rival); natureza quando foge do comum ("vampiro: só sangue; fraco ao
  sol"); últimos 3 acontecimentos.
- **Diário**: seção nova "Notícias e boatos" (o que o jogador sabe, novos
  marcados). O interruptor "Modo Vida" sai: vida e necessidades valem para
  todos, e quem desliga é o mundo (`life.enabled`, `survival.enabled`).
  O tempo automático continua lá.

### 6.15 Aventuras existentes

No primeiro turno depois do deploy: liga `world_on` e as necessidades de
todos, começando em 80 e com privação zero (ninguém começa morrendo),
sincroniza NPCs, atribui lugares, migra `life.relations` para a ficha
(`affinity`), põe os perfis (com natureza) na fila. Jobs `npc_day_tick` já na fila
passam a executar a crônica do dia. O passe automático a cada 5 turnos sai.

Os gatilhos `relation a|b` (`sim/triggers.py`) liam `life.relations`, numa
escala de −100 a 100 compartilhada pelos dois NPCs. Eles passam a ler a ficha:
a média da `affinity` dos dois lados (0 a 100), convertida para −100 a 100.
Mudanças fora de cena podem, portanto, disparar gatilhos e avançar ou falhar
missões: isso é desdobramento desejado. A trava é só a de morte (6.9).

## 7. Ordem de entrega

1. **Cena mais viva**: relógio em toda aventura com a hora vinda da prosa,
   sentimentos, postura por pontuação (7 posturas, com a regra de combate),
   ambiente básico (hora, clima, tipo de lugar, movimento), mente só com
   presentes e devolvendo sentimentos, contexto curto no adjudicador, rostos e
   aba NPCs mostrando sentimentos.
2. **Corpo e morte**: sede, necessidades para todos com estágios e avisos,
   privação letal, escassez, natureza e exceções (perfil com `nature`),
   checagem de morte única, morte real do jogador encerrando a aventura
   em derrota (seção 11).
3. **Mundo que anda**: perfis completos (job), lugares reais, ações por
   utilidade, encontros NPC↔NPC com relações que sobem e descem, desejos,
   eventos, mortes fora de cena com causa, migração (incluindo gatilhos
   `relation`).
4. **Notícias**: boatos, crônica do dia em lote (substitui `tick_day`),
   Diário "Notícias e boatos", função de modelo "Vida do mundo".

Cada fase vai ao ar sozinha (teste, depois produção), checando sessão do
Colab e tráfego antes.

## 8. Verificação

- Testes determinísticos (seed fixa) para: fusão e decaimento de
  sentimentos, pontuação de postura, clima, escolha de ação, encontros,
  desejos, boatos, travas de morte, migração.
- Teste de simulação longa: mundo fixo com 8 NPCs e 4 lugares rodando 7 dias
  do jogo. Invariantes: morto não age, relações dentro dos limites, eventos
  com teto, lugar preso respeitado, tempo dentro da meta.
- Respostas de IA com transporte falso (JSON bom, ruim e vazio) para perfil,
  crônica, adjudicador e mente.
- Testes do frontend (`node --test`) para os textos de sentimento, relação e
  notícia; capturas de tela em 1440 e 390.
- Medir chamadas de IA por turno antes e depois numa aventura de teste.

## 9. Decisões que tomei (o dono pode mudar)

1. Vida e necessidades ligadas para todos, jogador incluído (pedido do dono);
   o mundo pode desligar no JSON.
2. Todos podem morrer, sempre com causa e passando pela checagem de
   exceções (pedido do dono). Na cena, quem decide é a história.
3. Catch-up de ausência com teto de 1 dia do jogo.
4. Duas posturas novas: negociar e evitar.
5. Função de modelo nova "Vida do mundo", caindo no modelo da crônica.
6. Clima sorteado com a seed; a prosa vence.
7. Em qualquer conflito, a história vence a simulação, inclusive na hora do
   dia.
8. Ausência do jogador não move o tempo do jogo (só o tempo automático, se
   ligado).
9. O turno não fica mais lento: sentimentos e desejos vêm do passe que roda
   depois da resposta; o adjudicador só ganha 4 linhas de contexto.
10. Crônica paga só para dias que passam durante a partida; dias do tempo
    automático sem jogador usam texto pronto.
11. Combate só começa sozinho com margem clara e raiva ou ressentimento real;
    ruído nunca inicia briga.
12. Mortes e mudanças de relação fora de cena podem mexer em missões.
13. Clima e tipos de lugar genéricos, servindo para fantasia, ficção
    científica e mundo real; clima `nenhum` para lugares fechados.
14. Mundos que já têm uma volta da morte (os três iniciais) mantêm essa volta
    como a exceção daquele mundo; sem regra, a morte do jogador é real.
15. Sede é uma necessidade nova; fome e sede só matam depois de estágios e
    avisos (sede ~3 dias, fome ~3 semanas, ajustável pelo mundo).

## 10. Fica com quem constrói

Valores das tabelas (taxas, pesos de utilidade, decaimento, chances), lista
final de sentimentos, palavras-chave dos tipos de lugar, modelos de frase dos
eventos, prioridade dos jobs, desenho exato dos componentes da interface
(seguindo o estilo atual: texto solto e colorido, sem caixinhas).

## 11. Depois que o personagem do jogador morre

Decidido pelo dono (opção A): **a aventura termina em derrota**, como a morte
permanente já funciona hoje (`sim/ending.py`). O narrador fecha a história com
`PERMADEATH_LINE` e o final `lose`; a aventura recusa ações até o dono
reabrir ou desfazer o último turno. Nada de trocar de personagem.

Isso vale quando a checagem de morte (6.9) termina em "morre". Imortalidade,
volta por item ou efeito e a volta própria do mundo (`death.permadeath:
false` com instruções) acontecem antes e evitam o fim.

Descartada: o mundo continuar com outro personagem (opção B).
