# Paridade com o Voyage: a experiência do jogador

Data da pesquisa: 2026-12-10. Código comparado: `HEAD` 582a66b do aidungeon-local.

Este artigo compara o que um jogador faz no Voyage, o RPG com IA da Latitude
(beta aberto desde 26/08/2026, em web, iOS e Android), com o que o
aidungeon-local oferece hoje. Para cada comportamento ou situação, ele diz o
que o Voyage faz, com a fonte pública mais próxima, e o que existe aqui, com o
arquivo e o teste correspondentes. Também traz um critério de aceitação que
pode ser verificado.

Isto não é uma especificação fechada. O Voyage está em beta e muda toda semana
(foram 13 patches publicados entre setembro e dezembro). A maioria dos guias
oficiais tem de três a cinco frases. A meta do dono é **substituir o Voyage
localmente**, não clonar o Voyage: nada aqui copia texto, arte ou código da
Latitude. As descrições do Voyage são paráfrases.

## Como ler

Cada linha das tabelas tem um destes status:

| Status | Significado |
|---|---|
| **existe** | O comportamento existe aqui, com código e pelo menos um teste. |
| **parcial** | Existe uma parte, ou existe de outro jeito, ou falta teste do ponto central. |
| **lacuna** | Não há nada equivalente no código. |
| **incerto** | A fonte do Voyage é fraca ou secundária, ou o código não deixa claro o comportamento. |

Os caminhos são relativos a este arquivo (`docs/paridade-voyage/`). As fontes
externas aparecem abreviadas assim:

- **WN**: patch notes datadas em [voyage.io/whats-new](https://voyage.io/whats-new), a fonte oficial mais detalhada.
- **OB / EB / CB**: notas das versões [Open Beta](https://voyage.io/releases/open-beta) (26/08/2026), [Expanded Beta](https://voyage.io/releases/expanded-beta) (23/04/2026) e [Closed Beta](https://voyage.io/releases/closed-beta) (26/11/2025).
- **Help**: o guia oficial em [help.voyage.io/voyage](https://help.voyage.io/voyage/understanding-the-game-screen), quase todo datado de 25/11/2026. Cada link aponta para o artigo específico.
- **Sec.**: fonte secundária (imprensa, blogs). Vale só como indício.

## Resumo

O aidungeon-local já cobre o **núcleo de um jogo solo**:

- turno livre com motor de regras;
- conversa individual com NPC sem gastar turno;
- mapa com névoa e viagem;
- missões, combate, morte, sobrevivência e inventário com loja;
- níveis e títulos;
- desfazer, refazer a resposta e editar;
- voz, retratos e pinturas de cena.

As maiores diferenças estão em quatro frentes:

1. **Multiplayer social.** Aqui o dono convida por nome de usuário e controla a
   vez. O Voyage tem servidores públicos, convite por link ou código, chat do
   grupo, votos de remoção e de ausente, e turnos combinados.
2. **Retomada e histórico.** É possível renomear a aventura. Faltam slots ou ramos nomeados independentes, duplicação, lixeira
   nem "mostrar turnos anteriores" paginado.
3. **Avisos na tela.** Aqui faltam o popup de resposta bloqueada, o aviso de uso
   e os banners de manutenção. Parte disso não faz sentido num servidor local.
4. **Recursos do Voyage sem equivalente aqui.** São o "Visual Novel Mode" como
   modo principal (aqui é uma página separada), a nuvem de ideias de ação, a
   carta de Level Up e o "passaporte" de personagem reutilizável entre mundos.

Para o uso local de um dono com poucos amigos, as lacunas que mais pesam são:
chat do grupo, convite por link, saves nomeados e duplicáveis, carta de Level Up
e personagem reutilizável. Servidores públicos, planos pagos e votos de
moderação pesam pouco nesse cenário (ver [Prioridades](#prioridades-sugeridas)).

Evidência de que os testes citados passam no `HEAD`: 16 arquivos de teste do
backend (`135 passed`, rodados com `unshare -n`, isolados da rede) e a suíte do
frontend (`node --test`, `130 pass`).

O catálogo local também preserva personagens de histórias. A importação opcional de memória para uma participação é independente do passaporte do jogador e da duplicação de campanha. [Catálogo local](../../backend/app/character_catalog.py)

## 1. Descoberta e retomada

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Achar um mundo para jogar | Página Discover; contas novas veem um Quickstart com mundos recomendados (WN 26/08; [Help: mods e remix](https://help.voyage.io/voyage/using-mods-and-remixing-worlds)). | A Home junta mundos e aventuras ([homeEntry.js](../../frontend/src/pages/homeEntry.js), teste [homeEntry.test.js](../../frontend/tests/homeEntry.test.js)). Há catálogo e publicações locais ([routes/publications.py](../../backend/app/routes/publications.py#L103)) e um navegador de mundos do Voyage com chave do próprio dono ([VoyageWorlds.jsx](../../frontend/src/pages/VoyageWorlds.jsx), [routes/scenarios.py:192](../../backend/app/routes/scenarios.py#L192)). | parcial | Uma conta sem aventuras abre a Home e vê pelo menos um mundo jogável com botão de começar em 1 clique. |
| Mundos recomendados para iniciante | Quickstart na primeira entrada (WN 26/08). | Nenhuma tela de primeira entrada. | lacuna | Primeiro login mostra uma seleção curta de mundos prontos, que pode ser dispensada e não volta depois. |
| Continuar de onde parou | Salva a cada turno; a Home lista os saves e tem um botão "Saves" para os antigos ([Help: salvar e voltar](https://help.voyage.io/voyage/saving-your-progress-and-returning-to-a-game)). | Todo turno é gravado no SQLite; a Home lista as aventuras para continuar ([homeEntry.js](../../frontend/src/pages/homeEntry.js)). | existe | Fechar a aba no meio de uma aventura e reabri-la mostra o último turno concluído, sem perda. |
| Recapitulação ao voltar | Recaps ao retornar; o objetivo atual fica acima da barra (OB). | Não há recap ao abrir. A barra da cena mostra a missão ativa ([MiniHud.jsx](../../frontend/src/components/MiniHud.jsx)). | parcial | Ao reabrir uma aventura parada há mais de N horas, um resumo de 2 a 4 frases aparece antes do feed e não entra na história. |
| Renomear, duplicar e restaurar saves | Renomear e duplicar saves; lixeira de 30 dias com desfazer (WN set–dez, 05/12). | Dá para renomear, apagar a aventura ([routes/adventures.py:474](../../backend/app/routes/adventures.py#L474)) e exportar ou importar ([routes/import_export.py](../../backend/app/routes/import_export.py)). Faltam duplicação, lixeira e desfazer exclusão. | parcial | Apagar uma aventura a move para a lixeira; dá para restaurá-la por 30 dias; duplicar cria uma cópia independente no mesmo turno. |
| Entrar numa partida pública em andamento | Lobby público; quem entra recebe orientação, recap e o botão "faça seu primeiro turno" (WN 28/09; OB). | Não há partidas públicas; só convite do dono. | lacuna (de baixa prioridade localmente) | — (só se o dono quiser mesas abertas) |

## 2. Criação de personagem

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Criação depende do mundo | O criador do mundo define as escolhas (armas, magias, profissão…) ([Help: criar personagem](https://help.voyage.io/voyage/creating-your-character-and-choosing-a-story-start)). | Personagens prontos do mundo, modo de jogo, nome e história opcionais ([StartingCharacter.jsx](../../frontend/src/components/StartingCharacter.jsx)); classes e atributos de pack ([routes/sim.py:472](../../backend/app/routes/sim.py#L472), testes em [test_sim_character.py](../../tests/test_sim_character.py)); teste de herói e modo na criação ([test_world_creation_and_dialogue.py:61](../../tests/test_world_creation_and_dialogue.py#L61)). | parcial | Um mundo que declara opções de escolha (ex.: 3 armas) mostra essas opções no formulário, e a escolha aparece no inventário no turno 1. |
| Traços em vez de raça e classe fixas | Traits flexíveis (ancestralidade, treino, origem); "perks" viraram Abilities (CB). | Traços e poderes por ator ([routes/sim.py:493](../../backend/app/routes/sim.py#L493), [routes/sim.py:517](../../backend/app/routes/sim.py#L517)); classe de pack grátis uma vez ([test_sim_character.py:135](../../tests/test_sim_character.py#L135)). | existe | Adicionar e remover um traço muda o bônus do próximo teste que o usa. |
| Escolher a abertura (story start) | Story starts e modos na criação; o host pode escrever a própria abertura, até 8.000 caracteres (WN 24/08). | Story starts por mundo, abertura não padrão respeitada ([test_story_starts.py](../../tests/test_story_starts.py)). | parcial | Na criação dá para escrever uma abertura própria (limite claro), e ela vira a action `start`. |
| Retrato do personagem | Retratos gerados e maiores; upload de retrato próprio no solo, limite de 10, invisível no multiplayer (WN 17/11); regenerar retrato em jogo público (WN 03/12). | Retrato gerado automaticamente para o jogador ([test_player_card.py:39](../../tests/test_player_card.py#L39)); remover retrato ([routes/cards.py:305](../../backend/app/routes/cards.py#L305)); referência por foto enviada ([test_turnaround.py:364](../../tests/test_turnaround.py#L364)). | existe | Enviar uma imagem como retrato substitui o gerado e aparece nos cartões da cena no turno seguinte. |
| Personagem reutilizável entre mundos ("passaporte") | Salvar o personagem e levá-lo a outro mundo (OB). | Há catálogo de personagens ([routes/character_catalog.py](../../backend/app/routes/character_catalog.py), [test_character_catalog.py](../../tests/test_character_catalog.py)). Não ficou claro se ele leva um herói jogável, com nível e itens, para outra aventura. | incerto | Criar uma aventura nova escolhendo um personagem salvo traz nome, retrato, história e voz; nível e itens só se o mundo permitir. |
| Voz fixa do personagem | Escolher uma voz persistente (OB). | Clonagem e escolha de vozes ([routes/voice.py:150](../../backend/app/routes/voice.py#L150), [routes/voice.py:455](../../backend/app/routes/voice.py#L455), [test_cloned_voices.py](../../tests/test_cloned_voices.py)). | existe | A voz escolhida para um personagem é a mesma em todas as falas dele, depois de recarregar a página. |

## 3. Interface (comum a desktop e celular)

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Disposição da tela | Barra superior com local e NPCs; história no meio; barra de ação embaixo; botões Character, Journal, Map e Chat ([Help: tela do jogo](https://help.voyage.io/voyage/understanding-the-game-screen)). | Barra da cena com pílulas Personagem, Diário e Mapa, mais hora, clima e lugar ([MiniHud.jsx:167](../../frontend/src/components/MiniHud.jsx#L167)); cartões de elenco com vida sobre a pintura ([castCards.js](../../frontend/src/components/avatar/castCards.js), [castCards.test.js](../../frontend/tests/castCards.test.js)); contrato em [2026-12-09-turno-voyage-contrato.md](../superpowers/specs/2026-12-09-turno-voyage-contrato.md). | parcial (falta **Chat**) | Os quatro atalhos (Personagem, Diário, Mapa, Chat) ficam visíveis sem rolagem a 1280×800 e a 412×840. |
| Painel lateral | Barra lateral com Character, Inventory, Quests e Journal (EB). | Gaveta com abas de ficha, NPCs, missões, mundo etc. ([components/drawer/](../../frontend/src/components/drawer/)). | existe | Cada atalho da barra abre direto a aba certa. |
| Falas com nome do falante | Retratos entram em cena ao falar; legendas no modo VN (OB). | Narração separada em blocos de diálogo com rótulo do falante ([prose.js](../../frontend/src/prose.js), [prose.test.js](../../frontend/tests/prose.test.js)). | existe | Uma fala entre aspas de um NPC presente aparece como bloco com o nome dele, sem repetir o nome no texto. |
| Histórico longo | A tela mostra os 10 últimos turnos; "Show Previous Turns" carrega o resto (WN 05/12). | O feed carrega o histórico da aventura; não achei paginação de turnos no [Play.jsx](../../frontend/src/pages/Play.jsx). | incerto | Uma aventura com 500 turnos abre em menos de 2 s, mostrando os últimos 10 e um botão para carregar os anteriores. |
| Acessibilidade por teclado | Setas, PgUp/PgDn, Home e End rolam a história; Tab alcança cards e retratos (WN 14/11, 03/12). | Enter envia, Shift+Enter quebra linha ([InputBar.jsx:285](../../frontend/src/components/InputBar.jsx#L285)); Esc fecha painéis ([GamePanel.jsx:335](../../frontend/src/components/GamePanel.jsx#L335)). Não há rolagem do feed por teclado documentada nem teste de foco. | parcial | Com só o teclado dá para enviar uma ação, abrir e fechar Personagem, Diário e Mapa, e rolar o feed. Um teste de navegação por Tab passa. |
| Sugestões de ação | "Nuvem de imaginação": o botão de brilho sugere ações; no celular a sugestão entra no campo para revisar antes de enviar (WN 03/12, 05/12). | Escolhas sugeridas pelo modelo ([routes/choices.py:23](../../backend/app/routes/choices.py#L23), [test_reliability_improvements.py:133](../../tests/test_reliability_improvements.py#L133)); botões de ações da história na barra ([InputBar.jsx:255](../../frontend/src/components/InputBar.jsx#L255)). | parcial | Tocar numa sugestão a coloca no campo, editável, e não envia sozinha. |

## 4. Turno livre e resolução

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Ação em texto livre | Texto livre na barra de ação ([Help: primeiro jogo](https://help.voyage.io/voyage/your-first-game-choose-a-world-create-a-character-take-a-turn)). | Abas Ação, Fala e História ([InputBar.jsx:8](../../frontend/src/components/InputBar.jsx#L8)); POST `/action` com streaming ([routes/generation.py:129](../../backend/app/routes/generation.py#L129)). | existe | Enviar texto livre gera narração em streaming, e o turno fica gravado. |
| Modos Fazer, Dizer e História | **Não encontrados no Voyage**: esses guias são do AI Dungeon. O Voyage tem "Voyage mode", com regras, e "Creative mode", sem regras e fora das salas públicas (WN 14/11). | Tem os dois: abas do/say/story e motor opcional (`engine=false` preserva o modo livre, segundo o contrato da barra da cena). | existe (diferença intencional) | Uma aventura sem pack de regras nunca mostra rolagem nem cartão de efeitos. |
| Teste com dado | Ações difíceis rolam dado modificado por skill, atributo e ability; o motor escolhe o que se aplica ([Help: skills e combate](https://help.voyage.io/voyage/skills-abilities-equipment-combat-and-progression)). Dificuldade desloca o dado em 10 ([Help: dificuldade](https://help.voyage.io/voyage/choosing-your-game-difficulty-and-game-mode)). | Rolagem no servidor e 8 faixas de desfecho ([sim/outcomes.py](../../backend/app/sim/outcomes.py), [sim/dice.py](../../backend/app/sim/dice.py)); teste rolado no servidor ([test_sim_routes.py:64](../../tests/test_sim_routes.py#L64)); `rules_roll` antes dos tokens ([test_sim_flow.py:105](../../tests/test_sim_flow.py#L105)). | existe | Repetir a mesma ação com uma semente fixa dá o mesmo desfecho, e o cartão do turno mostra a faixa e os modificadores. |
| Resultado visível do turno | Cards de resultado e efeitos visuais no modo VN (OB). | Cartão do turno com selo e efeitos ([TurnResultCard.jsx](../../frontend/src/components/TurnResultCard.jsx), [turnResultView.test.js](../../frontend/tests/turnResultView.test.js); efeitos em [sim/effects.py](../../backend/app/sim/effects.py), [test_sim_effects.py](../../tests/test_sim_effects.py)). | existe | Um turno que tira PV mostra o chip "-N PV" e atualiza a barra de vida do cartão do jogador sem recarregar. |
| Viajar pelo mapa gasta turno | Clicar no mapa para viajar consome um turno (Help: primeiro jogo). | A viagem grava sob o lock do turno, dá XP de descoberta e pode gerar encontro ([routes/world_map.py:45](../../backend/app/routes/world_map.py#L45), [test_sim_character.py:196](../../tests/test_sim_character.py#L196)). Não gera uma action no feed. | parcial | Viajar pelo mapa cria uma entrada no feed (ação e narração de chegada) e avança o relógio, igual a um turno digitado. |
| Botões de habilidades e itens | Botões de abilities e itens acima da barra (WN). | Botão 🎲 abre o GamePanel com ações do motor ([InputBar.jsx](../../frontend/src/components/InputBar.jsx); POST `/sim/action` em [routes/sim.py:1051](../../backend/app/routes/sim.py#L1051)). | parcial | Usar uma poção pelo botão consome o item e cura, e isso aparece como turno no feed ([test_sim_routes.py:92](../../tests/test_sim_routes.py#L92) cobre só a regra). |

## 5. Conversa individual com NPC, sem gastar turno

No código local, o histórico é consultado por aventura e NPC. A identificação do usuário participa da deduplicação de envios. Não há particionamento por jogador na leitura do histórico. Portanto, “individual” descreve o interlocutor, e a confidencialidade entre participantes é uma lacuna para mesas que a desejem. [Consulta do histórico](../../backend/app/routes/cards.py#L218)

Este é o ponto mais perto de paridade.

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Abrir conversa com um NPC | Clicar no retrato abre uma conversa que não avança a história ([Help: ações e conversa](https://help.voyage.io/voyage/taking-actions-talking-to-characters-and-exploring)). O menu "…" de um parágrafo também abre conversa com quem falou (WN 09/11). | Conversa na ficha do NPC, na gaveta ([NpcConversation.jsx](../../frontend/src/components/drawer/NpcConversation.jsx), montada em [NpcsTab.jsx:781](../../frontend/src/components/drawer/NpcsTab.jsx#L781)); rota [routes/cards.py:236](../../backend/app/routes/cards.py#L236). Não abre pelo cartão da cena. | parcial | Tocar no cartão de um NPC presente na cena abre a conversa em até 1 clique, sem sair da tela de jogo. |
| Não gastar turno nem tempo | Não avança a história (Help). | O prompt proíbe avançar o tempo e resolver ações ([routes/cards.py:262](../../backend/app/routes/cards.py#L262)); o teste confirma que a conversa não cria action ([test_world_creation_and_dialogue.py:38](../../tests/test_world_creation_and_dialogue.py#L38)). | existe | Depois de 5 falas privadas, o número de actions e o relógio do mundo não mudam. |
| A conversa vira memória da história | O que se diz no NPC chat passa a contar na memória da história (fix na WN 05/12). | Gravada como memória `dialogue` do NPC ([routes/cards.py:289](../../backend/app/routes/cards.py#L289)); memórias recentes dos NPCs da cena entram no contexto do narrador ([context_builder.py:409](../../backend/app/context_builder.py#L409), [npc_life.py:123](../../backend/app/npc_life.py#L123)). Não há teste ponta a ponta disso. | parcial | Uma promessa feita no chat privado aparece no prompt do narrador no turno seguinte, se o NPC estiver em cena (teste com LLM falso inspecionando as mensagens). |
| Repetição idempotente | — | O `request_id` repetido devolve a mesma fala; uma corrida dá 409 `chat_changed` ([routes/cards.py:243](../../backend/app/routes/cards.py#L243), [test_world_creation_and_dialogue.py:29](../../tests/test_world_creation_and_dialogue.py#L29)). | existe | — |
| NPC morto ou indisponível | — | 409 "não pode conversar agora" ([routes/cards.py:247](../../backend/app/routes/cards.py#L247)); morto não fala ([test_death_rules.py:19](../../tests/test_death_rules.py#L19)). | existe | O botão de conversa some ou fica desativado, com motivo, para NPC morto. |
| Limite de uso do chat | Helper grátis com cota e mensagem clara de espera ou limite (WN 03/12). | Sem cota (servidor local). | n/a | — |
| Censura de resposta no chat | As respostas do NPC seguem o ajuste de conteúdo do host e mostram o mesmo aviso de bloqueio (WN 05/12). | Sem filtro de conteúdo no chat. | n/a localmente | — |
| Desfazer um turno apaga conversas posteriores | Houve um fix para memórias duplicadas ao desfazer (WN 05/12). | Ao desfazer, apaga-se toda `npc_memories` com rowid acima da foto do turno ([game_engine.py:734](../../backend/app/game_engine.py#L734)). Isso provavelmente leva junto falas privadas feitas depois do turno desfeito. | incerto (risco) | Decidir e testar: depois de desfazer o turno N, as conversas privadas feitas após N permanecem, ou somem com aviso. |
| Sussurro privado dentro do turno | Não encontrado. | Não há. | n/a | — |

## 6. Chat entre jogadores e com o narrador

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Chat do grupo (fora da ficção) | Chat de grupo (EB); botão Chat na tela ([Help: turnos e chat](https://help.voyage.io/voyage/taking-turns-together-and-using-chat)). Um bug que deixava o chat influenciar a história foi corrigido (WN 17/11). | Nenhum chat entre jogadores. O "Atividade do mundo" ([LiveFeed.jsx](../../frontend/src/components/LiveFeed.jsx)) só mostra eventos. | **lacuna** | Numa mesa com 2 jogadores, uma mensagem no chat chega ao outro em até 2 s pelo SSE e **nunca** entra no prompt do narrador (teste inspecionando o contexto). |
| Perguntar ao narrador fora da ficção | "Narrator chat" com reset (EB) e "Ask the Narrator"/Assistant no menu de parágrafo (WN 09/11). | Há um assistente ([routes/assistant.py](../../backend/app/routes/assistant.py)) e meta-comandos ([meta_commands.py](../../backend/app/meta_commands.py)), mas o uso na partida não ficou claro. | incerto | Uma pergunta ao narrador ("quem é Lia?") recebe resposta baseada só no que o jogador já viu, sem criar turno. |
| Menções @ e digitação ao vivo | Menções @ (WN); digitação visível, que pode ser desligada (WN 05/10). | Não há. | lacuna | — (depende do chat do grupo) |

## 7. Narração, voz e imagem

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Narração em streaming | Texto do turno. | SSE de tokens ([routes/generation.py](../../backend/app/routes/generation.py), [sse.js](../../frontend/src/sse.js)). | existe | — |
| Voz (TTS) | Vozes persistentes por NPC, velocidade de 0,5× a 2×, World Voices; jogadores novos começam sem voz (WN 03/12). Oito vozes de narrador via Inworld (Sec., [Inworld](https://inworld.ai/customers/latitude)). | TTS e stream ([routes/voice.py:357](../../backend/app/routes/voice.py#L357)), plano de vozes ([voice_plan.py](../../backend/app/voice_plan.py), [test_voice_plan.py](../../tests/test_voice_plan.py)), narração ao vivo ([liveNarration.test.js](../../frontend/tests/liveNarration.test.js)). | existe (velocidade: incerto) | Um controle de velocidade de 0,5× a 2× vale para a próxima fala e fica salvo por usuário. |
| Ditado por voz (STT) | Não encontrado. | Ditado pelo microfone ([InputBar.jsx](../../frontend/src/components/InputBar.jsx), [liveDictation.test.js](../../frontend/tests/liveDictation.test.js)). | existe (além do Voyage) | — |
| Imagens de cena e retratos | Arte do local e retratos; modelos separados para história, retratos e áudio, com custo diferente ([Help: ajustes de IA](https://help.voyage.io/voyage/adjusting-ai-and-story-settings)). | Pintura de cena e retratos ([routes/scene.py](../../backend/app/routes/scene.py), [SceneBackdrop.jsx](../../frontend/src/components/SceneBackdrop.jsx)); modelo por função ([test_game_quality.py:81](../../tests/test_game_quality.py#L81)). | existe | — |
| Visual Novel Mode | Tela cheia com arte, retratos que entram ao falar, legendas e efeitos de combate; deixou de ser experimental em 03/12 (OB, WN). | Página separada [VisualNovel.jsx](../../frontend/src/pages/VisualNovel.jsx) ([visualNovel.test.js](../../frontend/tests/visualNovel.test.js)). | parcial | Um botão na tela de jogo alterna para o modo VN e volta, mantendo o turno e o campo de ação. |
| Música | Música gerada (Treblo, WN). | Não há. | lacuna (baixa) | — |

## 8. Mapa e viagem

A [comparação do mapa ilustrado com a grade local de cartões](plataforma-e-validacao.md#desktop-e-celular) mostra a diferença de navegação mesmo quando o destino e a viagem já existem no motor.

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Névoa em regiões não descobertas | Névoa com "?" (WN 02/11). | Névoa e revelação ([world_map.py:487](../../backend/app/world_map.py#L487); testes [test_world_map.py:191](../../tests/test_world_map.py#L191), [test_world_map.py:363](../../tests/test_world_map.py#L363)). | existe | — |
| Reinos e pontos de viagem | Realms com travel points e botão "usar ponto de viagem" (WN 09/11). | Reinos ([sim/realms.py](../../backend/app/sim/realms.py)); viagem a reino desconhecido dá 409 `realm_unknown` ([routes/world_map.py:56](../../backend/app/routes/world_map.py#L56)). | parcial | Um local marcado como ponto de viagem permite ir a outro ponto conhecido num clique, gastando um turno. |
| Faixa de nível no mapa | Mapas mostram a faixa de nível (WN 03/09). | Não encontrado. | lacuna (baixa) | — |
| Rotas inválidas | — | Viagem sem ligação é recusada ([test_world_map.py:33](../../tests/test_world_map.py#L33)). | existe | — |

## 9. Missões (Diário)

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Diário de missões | Tarefas dadas por NPCs ou metas do jogador; recompensas em XP, atenção dos NPCs e itens ([Help: missões e mapa](https://help.voyage.io/voyage/following-quests-and-navigating-the-map)). | Missões com estados, gatilhos e XP ([sim/quests.py](../../backend/app/sim/quests.py), [QuestPanel.jsx](../../frontend/src/components/drawer/QuestPanel.jsx), [test_sim_quests.py](../../tests/test_sim_quests.py)); XP pago uma vez ([test_sim_character.py:66](../../tests/test_sim_character.py#L66)); jornada completa do comerciante ([test_voyage_playthrough.py](../../tests/test_voyage_playthrough.py)). | existe | — |
| Meta criada pelo jogador | Possível (Help). | Só o dono edita missões; quem é convidado não ([test_sim_quests.py:99](../../tests/test_sim_quests.py#L99)). | parcial | Qualquer jogador cria uma meta pessoal no Diário, visível só para ele. |
| Missões secretas | — | Escondidas de quem é convidado ([test_sim_quests.py:348](../../tests/test_sim_quests.py#L348)). | existe | — |
| Concluídas recolhidas | Ficam recolhidas no diário (WN 03/12). | Não verificado no painel. | incerto | — |

## 10. Combate, vida e morte

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Regras definidas pelo criador | Vida dos inimigos, dano dos itens, cura por turno e se o jogador pode morrer ([Help: mecânicas](https://help.voyage.io/voyage/introducing-mechanics-and-rules)). | Combate com engajamento, fuga e rendição ([sim/combat.py](../../backend/app/sim/combat.py), [test_sim_combat.py](../../tests/test_sim_combat.py)); regras de morte do mundo ([sim/ending.py:35](../../backend/app/sim/ending.py#L35)). | existe | — |
| Estados perto da morte | Near Death, Dying e Dead; recuperação devolve 35% da vida; com morte permanente, epílogo (WN 26/08, 03/12). | Nocaute com instruções sem permadeath; permadeath encerra e recusa turnos; fim narrado uma vez ([test_sim_character.py:235](../../tests/test_sim_character.py#L235), [:249](../../tests/test_sim_character.py#L249), [:414](../../tests/test_sim_character.py#L414)); sede e fome matam ([test_sim_survival.py:51](../../tests/test_sim_survival.py#L51)). | existe (escala diferente) | O jogador caído vê o estado (caído ou morrendo) na barra, e a próxima ação aceita é só a que o mundo permite. |
| Dano entre jogadores | PvP pode ser desligado: ninguém fere nem rouba outro jogador (WN 17/11). | Não encontrado. | lacuna | Com "PvP desligado", uma ação de atacar outro jogador é recusada pelo motor, com mensagem. |
| Morte e próximo personagem | O próximo personagem herda as consequências (Sec., [arcanumrpgs](https://arcanumrpgs.com/blog/voyage-guide/)). | Reabrir o fim existe ([sim/ending.py:72](../../backend/app/sim/ending.py#L72)); não há "novo personagem no mesmo mundo". | incerto | — |

## 11. Inventário e economia

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Itens com bônus e equipar | Itens dão bônus; filtro por categoria e tier, com valor estimado (OB, WN 02/11). | Equipar, desequipar e bônus nas rolagens ([sim/gear.py](../../backend/app/sim/gear.py), [test_sim_character.py:91](../../tests/test_sim_character.py#L91), [:107](../../tests/test_sim_character.py#L107)); tier e ícone de itens novos ([test_game_quality.py:223](../../tests/test_game_quality.py#L223)). | existe | O inventário filtra por categoria e tier. |
| Moeda e comércio | Nome da moeda configurável (WN 14/11). Loja: não encontrada. | Ouro e moeda na barra; loja de comerciante ([sim/shops.py:56](../../backend/app/sim/shops.py#L56), [MerchantShop.jsx](../../frontend/src/components/drawer/MerchantShop.jsx)); vender ([test_world_creation_and_dialogue.py:33](../../tests/test_world_creation_and_dialogue.py#L33)). | existe (além do Voyage) | — |
| Item que não existe | — | Usar item ausente dá 409 ([test_sim_routes.py:114](../../tests/test_sim_routes.py#L114)); frase não vira item ([test_sim_intent_guard.py](../../tests/test_sim_intent_guard.py)). | existe | — |

## 12. Progressão

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| XP e nível | Inimigos mais fortes dão mais XP (WN 19/11). | Curva de nível por pack e mundo, XP de morte, missão e descoberta ([sim/progress.py](../../backend/app/sim/progress.py), [progression.py](../../backend/app/progression.py), [test_sim_character.py:24](../../tests/test_sim_character.py#L24), [test_progression.py](../../tests/test_progression.py)). | existe | — |
| Carta de Level Up | Carta com pontos de atributo, abilities, traits e títulos (WN 28/09); escolher título no meio do turno (WN 05/12). | O efeito `level` aparece no cartão do turno, e o gasto de atributo existe ([test_sim_character.py:36](../../tests/test_sim_character.py#L36)). Não há uma carta que obrigue ou convide a gastar os pontos. | parcial | Subir de nível abre uma carta com os pontos disponíveis; fechar sem gastar deixa um selo na pílula Personagem até gastar. |
| Aprender jogando | Skills e abilities novas surgem com o uso ([Help: skills](https://help.voyage.io/voyage/skills-abilities-equipment-combat-and-progression)). | Aprendizado por uso ([sim/learning.py](../../backend/app/sim/learning.py)); efeito `skill_level`. | existe | — |

## 13. Multiplayer, dono e mestre (coop/DM)

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Tamanho da mesa | Até 8 em servidores públicos ([PR Newswire 26/08](https://www.prnewswire.com/news-releases/latitude-opens-voyage-to-everyone-introducing-the-second-generation-of-ai-roleplay-302860961.html)); coop privado com até 4 convidados, e só o host gasta uso (OB). | Sem limite explícito; participantes = dono + shares ([db.py:815](../../backend/app/db.py#L815)). | parcial | Uma mesa com 4 jogadores conectados recebe os eventos de turno de todos em até 2 s. |
| Convite | Link ou código ("Join with Code"), em Settings > Party ([Help: multiplayer](https://help.voyage.io/voyage/starting-or-joining-a-multiplayer-game)). | O dono adiciona por **nome de usuário** já cadastrado pelo admin ([routes/adventures.py:578](../../backend/app/routes/adventures.py#L578), [schemas.py:218](../../backend/app/schemas.py#L218), [routes/users.py:26](../../backend/app/routes/users.py#L26)); testes em [test_share_turns.py:44](../../tests/test_share_turns.py#L44). | parcial | O dono gera um link com validade; quem abre o link, autenticado, entra na mesa e é levado à criação de personagem. O link pode ser revogado. |
| Personagem obrigatório | Cada jogador cria o seu. | Numa mesa compartilhada é preciso personagem para agir, inclusive o dono (428) ([routes/generation.py:60](../../backend/app/routes/generation.py#L60), [test_multiplayer_live.py:281](../../tests/test_multiplayer_live.py#L281)). | existe | — |
| Como os turnos funcionam | Todos agem e o jogo combina as ações; não está claro se é simultâneo ou em ordem ([Help: turnos](https://help.voyage.io/voyage/taking-turns-together-and-using-chat)). Ferramentas do host: timer de turno, narração sincronizada, esconder ações até resolver, encerrar o turno manualmente (EB). | Turno em rodízio (`turn_mode`/`turn_user`, 403 `not_your_turn`) ou livre ([routes/generation.py:68](../../backend/app/routes/generation.py#L68); [test_share_turns.py:114](../../tests/test_share_turns.py#L114), [:171](../../tests/test_share_turns.py#L171)). Não há combinação de ações num único turno, nem timer. | parcial | Modo "rodada": cada jogador envia uma ação; quando todos enviam ou o timer acaba, uma única narração resolve todas, e cada ação aparece com o nome do autor. |
| Mestre humano (DM) | O DM conduz a cena, fala pelos NPCs e intervém antes de o turno resolver (OB); em jogos assíncronos, ações esperam numa fila com o DM offline (WN 28/09). | `dm_mode`: ações de jogadores viram intenções numa fila que o dono aprova ou rejeita ([routes/adventures.py:504](../../backend/app/routes/adventures.py#L504), [DmTray.jsx](../../frontend/src/components/DmTray.jsx), [test_dm_mode.py:87](../../tests/test_dm_mode.py#L87)); só o mestre continua, refaz ou cancela ([test_dm_mode.py:380](../../tests/test_dm_mode.py#L380)); fatos privados do mestre ([test_dm_mode.py:204](../../tests/test_dm_mode.py#L204)). | existe | — |
| Controles do dono | Define as configurações, convida e remove jogadores ([Help: controles do dono](https://help.voyage.io/voyage/game-owner-controls)). | Só o dono escreve; quem é convidado só lê ([test_share_turns.py:80](../../tests/test_share_turns.py#L80)); remover share ([routes/adventures.py:598](../../backend/app/routes/adventures.py#L598)). | existe | — |
| Votos de remoção e de ausente; denúncia | Voto de kick ou ban, revisado por IA, com contestação; voto de "ausente" exige 2 turnos perdidos (WN 05/12; [diretrizes](https://help.voyage.io/faq/voyage-community-guidelines)). | Não há (o dono remove direto). | n/a localmente | — |
| Narração ao vivo para todos | Narração sincronizada (EB). | Eventos ao vivo por SSE com Last-Event-ID ([routes/events.py:134](../../backend/app/routes/events.py#L134), [Play.jsx:692](../../frontend/src/pages/Play.jsx#L692), [test_live_events.py](../../tests/test_live_events.py)); o ator é registrado ([test_multiplayer_live.py:74](../../tests/test_multiplayer_live.py#L74)). | existe | — |

## 14. Save, desfazer, refazer e editar

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Desfazer turno | Existe, com vários fixes; em Creative Mode, botão para quem tem permissão; **desligado em salas com várias parties** (WN 02/11, 09/11). | Desfaz o último turno, nunca a abertura, e restaura o estado do motor ([game_engine.py:1841](../../backend/app/game_engine.py#L1841)); evento ao vivo após o commit ([test_live_events.py:134](../../tests/test_live_events.py#L134)); botão "Desfazer o último turno" ([Play.jsx:1783](../../frontend/src/pages/Play.jsx#L1783)). | existe | Numa mesa com vários jogadores, só o dono ou mestre pode desfazer, ou o desfazer fica desligado; hoje quem não participa toma 404 no middleware ([access.py:63](../../backend/app/access.py#L63)), mas a rota [routes/adventures.py:698](../../backend/app/routes/adventures.py#L698) não recebe o usuário. Assim, pela leitura do código, qualquer convidado desfaz o último turno, mesmo fora da vez ou com `dm_mode` (**verificar com teste**). |
| Refazer a resposta (retry) | "Rewrite" de turno citado, sem guia. | Retry ([routes/generation.py:160](../../backend/app/routes/generation.py#L160)); um retry cancelado preserva a resposta anterior ([test_reliability_improvements.py:68](../../tests/test_reliability_improvements.py#L68)). | existe | — |
| Editar um trecho | Não encontrado (o menu de parágrafo tem copiar, perguntar e avaliar). | PATCH da action marca `edited_at` ([routes/actions.py:13](../../backend/app/routes/actions.py#L13), [game_engine.py:1909](../../backend/app/game_engine.py#L1909)). | existe (além do Voyage) | — |
| Refazer depois de desfazer (redo) | Não encontrado. | Não há rota de redo; só um comentário ([Play.jsx:1002](../../frontend/src/pages/Play.jsx#L1002)). | lacuna (baixa) | — |
| Exportar | Cópia do save em Settings > Game (WN). | Exportar e importar ([routes/import_export.py:55](../../backend/app/routes/import_export.py#L55), [test_adventure_mgmt.py](../../tests/test_adventure_mgmt.py)). | existe | — |

## 15. Situações excepcionais

| Situação | Voyage | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|---|
| Queda de rede no meio do turno | Dar refresh é seguro ([Help: sair e reconectar](https://help.voyage.io/voyage/leaving-reconnecting-and-continuing-a-shared-game)); fixes de reconexão (WN 09/11, 03/12). | A geração termina e grava mesmo se o cliente cair, sem vazar o lock ([routes/generation.py:93](../../backend/app/routes/generation.py#L93)); o SSE reconecta com Last-Event-ID; banner de offline ([OfflineBanner.jsx](../../frontend/src/components/OfflineBanner.jsx)); TTS e STT cancelam quando o cliente cai ([test_voice_disconnect.py](../../tests/test_voice_disconnect.py)). | existe | Cortar a rede por 10 s durante um turno e voltar mostra o turno completo, sem duplicar, depois de no máximo um refresh. |
| Duas ações ao mesmo tempo | — | 409 `generation_in_progress` ([game_engine.py:1692](../../backend/app/game_engine.py#L1692)). | existe | A UI mostra "aguarde" em vez de erro genérico. |
| Cancelar geração | — | Cancelar desfaz a ação do jogador ([routes/generation.py:169](../../backend/app/routes/generation.py#L169), [test_reliability_improvements.py:18](../../tests/test_reliability_improvements.py#L18)). | existe | — |
| Jogador ausente na vez | Voto de ausente após 2 turnos perdidos (WN 05/12); timers de turno (EB). | Com rodízio ligado, a vez trava até a pessoa agir; o dono só pode desligar o rodízio. Há passagem da vez ao remover alguém ([db.py:842](../../backend/app/db.py#L842)). | lacuna | Com rodízio, se o jogador da vez não agir em X minutos (configurável), a vez passa ao próximo e o feed registra "pulou a vez". |
| Resposta bloqueada por segurança | Popup "Response blocked" com o motivo; a ação volta ao campo; dá para reportar erro (WN 03/12). Ajustes Safe ou Mature ([Help: conteúdo](https://help.voyage.io/voyage/content-preferences-and-safety-settings)). | Sem filtro de conteúdo do narrador; o modelo é do dono. | n/a (decisão do dono) | Se algum dia houver filtro: a ação volta ao campo e o motivo aparece, sem gravar turno. |
| Erro do modelo (LLM fora) | Mensagens de espera e de limite (WN 03/12). | 503 com código e mensagem; NPC sem resposta dá 502 "tente novamente" ([routes/cards.py:280](../../backend/app/routes/cards.py#L280)). | parcial | Com o LLM fora do ar, enviar uma ação mostra "narrador indisponível" e devolve o texto ao campo, sem perder o que foi digitado. |
| Limite de uso e planos | Free tem uma demo de solo e uso ilimitado no público; planos pagos ($14.99 a $99.99) têm uso "core" ilimitado e um pool semanal premium ([blog Voyage Unlimited](https://blog.voyage.io/voyage-unlimited), [App Store](https://apps.apple.com/us/app/voyage-ai-rpg-platform/id6760365760)); avisos em 75% e 90% (WN 11/2026). | Não há planos. O orçamento de imagem por GPU é o mais próximo ([routes/images.py:772](../../backend/app/routes/images.py#L772), [test_image_budget.py](../../tests/test_image_budget.py)). | n/a | — |
| Manutenção | Banner com contagem regressiva (WN 28/09). | Não há aviso de deploy ou reinício para quem está jogando. | lacuna (baixa) | Antes de reiniciar, o servidor emite um evento que mostra um banner "voltamos em ~N min". |
| Mundo com regras quebradas | — | Seções malformadas dão 422, não 500 ([test_sim_character.py:399](../../tests/test_sim_character.py#L399)); um efeito que falha desfaz o gatilho inteiro ([test_sim_story.py:119](../../tests/test_sim_story.py#L119)). | existe | — |

## 16. Desktop, web e app instalado

O que se sabe do Voyage:

- Roda na web (voyage.io), no iOS e no Android (OB).
- **Não achei um app de desktop próprio** para Windows ou Mac. O app de iOS roda
  em Macs com chip M1 ou mais novo, mas a App Store o marca como não verificado
  para macOS ([App Store](https://apps.apple.com/us/app/voyage-ai-rpg-platform/id6760365760),
  versão 1.1.52 de 20/11).
- O site publica um manifest com `display: standalone`
  ([manifest](https://voyage.io/manifest-voyage.webmanifest)). Isso **permitiria**
  instalá-lo como PWA, mas a Latitude não anuncia isso. É dedução, não fato
  comprovado.
- Notificações do navegador chegaram em 05/12 (WN).
- Na web e no app, os comportamentos de jogo descritos acima parecem iguais. As
  diferenças documentadas são pequenas: no celular, a sugestão de ação vai para
  o campo em vez de ser enviada (WN 05/12), e um selo de notificação só do
  celular apareceu na web por engano (WN).

O que existe aqui:

| Aspecto | aidungeon-local | Status | Critério de aceitação |
|---|---|---|---|
| Instalável como app | Manifest com `display: standalone` e ícones ([manifest.webmanifest](../../frontend/public/manifest.webmanifest)); service worker registrado ([main.jsx:39](../../frontend/src/main.jsx#L39)) e testado para não guardar o HTML como JS ([serviceWorker.test.js](../../frontend/tests/serviceWorker.test.js)). | existe (PWA) | No Chrome do desktop, o ícone "Instalar" aparece, e o app instalado abre direto na Home. Ainda **não foi verificado num navegador real** nesta pesquisa. |
| App de desktop nativo | Não há Electron nem Tauri ([frontend/package.json](../../frontend/package.json)). | Sem aplicativo desktop nativo identificado em nenhum dos dois. A PWA é confirmada no nosso código. | — |
| Layout desktop e celular | Pontos de quebra a 767 px, 639 px e 1280 px ([Play.css](../../frontend/src/pages/Play.css)); medido a 1600×900, 1280×800 e 412×840 no commit 582a66b, com Chrome sem janela. | existe | O texto da história nunca fica com menos de 280 px de altura nesses três tamanhos. |
| Atalhos de desktop | Enter e Esc (ver seção 3). | parcial | Ver o critério de teclado na seção 3. |
| Notificações | Não há notificação do navegador (ex.: "é a sua vez"). | lacuna | Numa mesa com rodízio, quando chega a vez do jogador com a aba em segundo plano, uma notificação do navegador aparece (com permissão). |
| Uso offline | Banner de offline; o service worker serve só a casca da página. Jogar exige o servidor. | parcial (igual ao Voyage, que é online) | — |

## Prioridades sugeridas

Esta ordem pensa no uso local, com o dono e poucos amigos. O dono pode
reordenar.

1. **Chat do grupo** (seção 6), que fica fora do prompt do narrador. É barato,
   porque o SSE de eventos já existe, e é o maior buraco social.
2. **Conversa com NPC pelo cartão da cena**, com teste de que a fala chega ao
   narrador (seção 5). Também decidir o que o desfazer faz com falas privadas
   posteriores.
3. **Convite por link** e **vez que expira** (seções 13 e 15).
4. **Rodada combinada**: todos agem e uma narração resolve tudo (seção 13). É o
   item mais caro; vale a pena se a mesa costuma ter 3 ou mais pessoas.
5. **Carta de Level Up** e **personagem reutilizável** (seções 12 e 2).
6. **Saves**: duplicar, lixeira e histórico paginado (seções 1 e 3).
7. **Checar a permissão do desfazer** numa mesa compartilhada (seção 14).
   Quem é de fora é barrado, mas a rota não diferencia o dono de um convidado,
   nem respeita a vez ou o `dm_mode`. O Voyage desliga o desfazer em salas com
   várias parties. Pode ser intencional; precisa de decisão e de um teste.

## Ressalvas

- **Fontes do Voyage.** Os guias oficiais são curtos; o feed de patch notes
  (WN) é a fonte mais rica, mas descreve mudanças, não o comportamento
  completo. Há um vão no feed entre 05/10 e 02/11. Discord e Reddit não foram
  consultados. A home de voyage.io e o blog da Latitude só renderizam com
  JavaScript, e a página do Google Play voltou truncada.
- **Guias do AI Dungeon.** Os guias de Do/Say/Story, Retry e créditos no mesmo
  help center são do AI Dungeon, não do Voyage. Não foram usados como
  comportamento do Voyage.
- **Preços.** Variam entre fontes: imprensa antiga cita US$ 15/30/50, e a App
  Store lista US$ 14.99 a 99.99. Nada disso importa para a versão local.
- **"Incerto" no código.** Paginação do histórico, envio do personagem salvo
  para outra aventura, painel de missões concluídas e o assistente dentro da
  partida foram vistos só por busca no código. Não foram exercitados na tela.
- **PWA.** A instalação, aqui e no Voyage, não foi testada num navegador real.
- **Conferência.** Os fatos externos foram levantados por um subagente
  independente. Os pontos centrais (conversa com NPC na memória, resposta
  bloqueada, voto de ausente, upload de retrato, histórico em 10 turnos) foram
  conferidos no texto bruto das patch notes. Os status do lado local foram
  conferidos no código e nos testes do `HEAD` 582a66b.
