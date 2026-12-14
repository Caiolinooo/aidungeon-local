# Paridade com o Voyage: autoria, Studio e formato de mundo

Pesquisa de 2026-12-10. Este arquivo compara a autoria e a plataforma **Voyage** da Latitude com o que o aidungeon-local já faz. O objetivo é substituir os serviços do Voyage por recursos locais e de autoria própria, sem depender deles para jogar.

Ele não muda o app. Cada linha da matriz traz a fonte pública, o grau real de correspondência, o link para o nosso código, rota ou teste, as dependências e o critério de aceitação.

> **Voyage não é o AI Dungeon legado.** São dois produtos da mesma empresa. O AI Dungeon legado tem aventuras, *story cards*, *memory*, *author's note* e backup `.zip`. O Voyage tem mundos V38 com entidades, o Creator Studio, a Creator API, mods com `shortId`, triggers, quests e a World Engine. O nosso importador e exportador `.zip` ([backend/importer.py](../../backend/importer.py), [backend/exporter.py](../../backend/exporter.py), rota [`/api/import/aidungeon`](../../backend/app/routes/import_export.py)) cobre **só o AI Dungeon legado** e não conta como paridade com o Voyage. Ver seção 7.

---

## 1. Fontes e como ler

| Peso | Fonte | O que vale |
|---|---|---|
| **Oficial (contrato)** | `GET https://api.aidungeon.com/creator/v1/openapi.json`: "Voyage Creator API", versão `1.5.0-preview`, OpenAPI 3.1. É público e não exige chave. | Lista canônica de rotas, formatos e status. Diz: *"Creator Studio chat and Studio agent operations are intentionally excluded."* |
| **Oficial (fluxo)** | `GET https://api.aidungeon.com/creator/v1/agent-guide.md`: "Voyage Creator API agent guide". É público. | Fluxo seguro de edição, ETag/If-Match, entidades V38 (revisão 4), revisões, upgrade de versão, mods, playtests, mídia, limites de upload e regras de erro. |
| Oficial (produto) | `https://voyage.io/studio` (Studio), `https://voyage.io/catalog/{worlds,mods}/page/N` (listagem pública), `https://beta.voyage.io/studio/api-docs` (referência da API, página SPA, mesmo conteúdo do OpenAPI) | Onde o autor revisa o mundo e a listagem pública que o nosso índice lê. |
| Oficial (wiki de criação) | `https://latitudegames.notion.site/world-creation-wiki` (Notion da Latitude, "Voyage World Creation Wiki", criada em 2025-11-02 e editada pela última vez em 2025-12-26, antes do lançamento; fala em "World Editor" e "World Generator") | Navegação por seções, "full JSON Editor", varinha mágica de IA com "Approve AI" |
| Oficial (ajuda) | `https://help.voyage.io/` (Latitude Guidebook, seção Voyage, guias atualizados em 2026-11-25) e `https://voyage.io/studio/api-docs/{getting-started,agent-specification,worlds,revisions,publishing,mods-and-usage,media,analytics,reference}` | Studio, assistente, mods e remix, publicação, regras da comunidade, acesso e planos. Detalhes na seção 11 |
| Não oficial, mas de funcionário | `https://github.com/nikolaj-lat/World-Puppeteer` (MIT, criado em 2026-04-25; 56 de 60 commits com e-mail @latitude.io; repositório pessoal, fora da org `latitudegames`) | Montagem de Claude Code para criar mundos. **Não** é documentação oficial |
| **Comunitária (formato)** | `https://api.unofficial.voyage/sections.json`: índice corrente com **73 entradas** (seções de schema, páginas de apêndice e `mods/modding`). `schema.json` declara `heroesVersion: 38` (literal). `guides.json` cita "V38 schema reference". | Seções, campos e limites de tamanho do formato. O site extrai o schema do JavaScript do Studio a cada patch e compara com o validador do Voyage (página `appendix/methodology`). **Não é da Latitude.** Pela própria página, regra é só o que "Voyage requires, rejects or enforces". O resto é orientação. |

Confirmação da versão: a pesquisa inicial dizia V38, e o índice corrente continua em **V38**. O guia oficial fala em "preview 1.5, V38 revision 4" e `EngineVersion = {heroesVersion, compatibilityRevision}`.

### Graus de correspondência usados

- **Equivalente**: o nosso motor faz a mesma coisa com dados nossos, e um teste prova isso.
- **Parcial**: existe um equivalente nativo mais simples. A linha diz o que falta.
- **Importa (perda)**: só lemos do Voyage e convertemos para o formato nativo com perda declarada. Não há autoria nativa equivalente.
- **Ponte externa**: funciona só chamando um serviço do Voyage (Creator API ou voyage.io). Não conta como substituição.
- **Ausente**: não existe.
- **Plataforma** identifica funções que só são necessárias ao abrir a instância a outros usuários ou publicar conteúdo. A matriz de plataforma inclui a alternativa autohospedada.

---

## 2. Matriz A: plataforma, Studio e Creator API

Os caminhos são relativos a este arquivo. "API oficial" = OpenAPI/agent-guide da seção 1.

| # | Função do Voyage | Fonte pública | Nosso equivalente | Grau | Dependências | Aceitação |
|---|---|---|---|---|---|---|
| A1 | **Studio: editor visual por pastas** (Content file tree, uma pasta por componente, id ao lado do título) | Comunitária `appendix/entities`; guia oficial (tabela de componentes) | [ScenarioEditor.jsx](../../frontend/src/pages/ScenarioEditor.jsx) (rota `/scenarios/:id/edit`) + [WorldEntitiesEditor.jsx](../../frontend/src/components/WorldEntitiesEditor.jsx), que tem só 5 seções visuais: personagens iniciais, itens, comerciantes, missões e facções | Parcial | Formato nativo [sim/world.py](../../backend/app/sim/world.py) | Cada seção nativa de `KNOWN_KEYS` ([world.py:75](../../backend/app/sim/world.py)) tem formulário próprio. Um teste de frontend cria, edita e apaga uma linha por seção sem tocar no JSON. |
| A2 | **Alternância JSON** (botão "JSON" no topo do Studio, documento inteiro colável) | Guia comunitário `build-a-world-with-an-ai-agent` ("toggle JSON (top-right)") | [WorldConfigEditor.jsx](../../frontend/src/components/WorldConfigEditor.jsx), `<details>` "Configuração completa (JSON)" sincronizado com o editor visual | Equivalente (para o formato nativo) | `GET/PUT /api/scenarios/{id}/world` ([scenarios.py:60-98](../../backend/app/routes/scenarios.py)) | Já coberto por [test_sim_world.py](../../tests/test_sim_world.py) `test_scenario_world_routes_and_adventure_install`. Ver seção 5 para as regras entre os dois modos. O wiki oficial também cita um "full JSON Editor" (seção 11). |
| A3 | **Validação draft vs publish** (`POST /validate` com `stage: draft|publish`, devolve `errors` e `warnings`; no rascunho os limites valem 1,5×) | API oficial `ValidationRequest`/`ValidationResponse`; comunitária `appendix/size-limits` | `POST /api/scenarios/world/validate` → `world.validate` devolve `(clean, errors, warnings)` ([scenarios.py:44](../../backend/app/routes/scenarios.py), [world.py:288](../../backend/app/sim/world.py)) | Parcial | Não há estágio "publish" nem limite por campo medido como o Voyage mede | Aceitar `stage` e aplicar limites mais duros na publicação ([publications.py:91](../../backend/app/publications.py)). Teste: um mundo passa no rascunho e é recusado ao publicar. |
| A4 | **Creator API: listar, baixar, criar, substituir (ETag/If-Match), criar entidade com id do servidor, reordenar, duplicar, lixeira e restaurar** | API oficial `/worlds*`, `/worlds/{id}/entities`, `/order`, `/duplicate`, `/restore` | Leitura: `GET /api/scenarios/creator/voyage/worlds[/{id}]` e importar ([scenarios.py:192-243](../../backend/app/routes/scenarios.py), [voyage_creator.py](../../backend/app/voyage_creator.py)) com UI [VoyageStudioCatalog.jsx](../../frontend/src/components/VoyageStudioCatalog.jsx). Localmente: CRUD de cenário (`/api/scenarios`), "duplicar" no ScenarioEditor, apagar sem lixeira | Ponte externa (leitura) + Parcial (local) | Chave `sk-voyage-v1-…` salva por usuário ([voyage_mod.py:49-86](../../backend/app/voyage_mod.py), [VoyageKey.jsx](../../frontend/src/components/VoyageKey.jsx)) | **Local:** uma API própria e documentada em [docs/openapi.yaml](../openapi.yaml) para um agente externo editar mundos: ETag e If-Match no `PUT /world` (412 em conflito), id estável por registro e lixeira com restauração. **Ponte:** nunca escrever no Voyage. A leitura continua opcional. |
| A5 | **Assistente do Studio** (chat e agente que edita o mundo, com "chat undo") | API oficial: o contrato *exclui* "Creator Studio chat, Studio agent conversations, agent runs, cancellation, chat undo" e confirma que existem | [assistant.py](../../backend/app/assistant.py) com rotas `/api/assistant/{scenario,generate,field,card,sync-plot,web-search}` ([routes/assistant.py](../../backend/app/routes/assistant.py)); [world_draft.py](../../backend/app/world_draft.py) (`POST /api/scenarios/world/generate`); [mod_draft.py](../../backend/app/mod_draft.py) (`POST /api/mods/generate`) | Parcial | LLM local ou configurado ([llm_client.py](../../backend/app/llm_client.py)) | O assistente edita o **JSON de mundo** (não só cards e campos de texto) com diff visível e desfazer. Teste: um pedido em linguagem natural gera um patch validado por `world.validate`, e "desfazer" volta ao hash anterior. |
| A6 | **Versionamento do rascunho** (revisões imutáveis, baixar revisão, restaurar para frente como nova cabeça) | API oficial `/revisions`, `/revisions/{id}/restore`; agent-guide "Restore is forward-only" | Só a **publicação** tem versões imutáveis ([publications.py](../../backend/app/publications.py), `GET /api/publications/{id}/versions/{v}`), e só os **mods** ([mods.py:438](../../backend/app/mods.py), `POST /api/mods/{id}/versions`). O rascunho do cenário (`world_config`) é sobrescrito no `PUT` | Parcial | Tabela de revisões de cenário (migration nova) | Cada `PUT /world` grava uma revisão com hash. É possível listar, baixar e restaurar como nova cabeça sem apagar nada. Teste análogo a `test_version_rows_reject_update_and_delete` ([test_publications.py](../../tests/test_publications.py)). |
| A7 | **Versão do motor e upgrade** (`heroesVersion` + `compatibilityRevision`, upgrade confirmado, 409 `studio_version_mismatch`) | API oficial `/version-upgrade`, `EngineVersion` | Nenhum campo de versão no `world_config`. Migrations de banco ([backend/migrations](../../backend/migrations)) | Ausente | — | Gravar `format_version` no JSON nativo e migrar mundos antigos ao carregar, com aviso. Teste com um mundo da versão anterior. |
| A8 | **Mods** (mundo do tipo Mod, `mods: [{shortId, version|null}]`, ordem com "o mod de baixo vence", *Apply* explícito, prévia de impacto e de limite) | Comunitária `mods/modding`; API oficial `/mods`, `/mods/{id}/changes`, `/worlds/{id}/mod-impact`, `/consumer-count` | Catálogo local de mods com versões imutáveis, aplicação por aventura e por mundo, ligar e desligar ([mods.py](../../backend/app/mods.py), [routes/mods.py](../../backend/app/routes/mods.py), [ScenarioMods.jsx](../../frontend/src/components/ScenarioMods.jsx), [ModsModal.jsx](../../frontend/src/components/ModsModal.jsx), página `/catalog/mods` [Mods.jsx](../../frontend/src/pages/Mods.jsx)). Importação de mod publicado do Voyage pela Creator API: `POST /api/mods/voyage/import` + [voyage_mod.py](../../backend/app/voyage_mod.py) | Parcial (local) + Importa (perda) | [test_mods.py](../../tests/test_mods.py), [test_mods_worlds.py](../../tests/test_mods_worlds.py), [test_voyage_mod.py](../../tests/test_voyage_mod.py) | O mod local **só adiciona**: cards e links novos, append de instruções, gatilhos e trocas de nome. Ele não altera nem remove registros do mundo, e não há prévia de impacto. Aceitação: prévia "o que entra, o que muda, o que estoura limite" antes de aplicar, e ordem definida entre mods com regra de precedência testada. |
| A9 | **Publicação e distribuição** (publicar/despublicar, `visibility` private/unlisted, `isUnremixable`, `isLocked`, moderação da capa e do texto, classificação Mature, remix com linhagem) | API oficial `/publish`, `/unpublish`, `/moderation`, `EditableWorld` | Catálogo local de publicações: snapshot canônico, versão por hash, remix com linhagem, curtir e apagar ([publications.py](../../backend/app/publications.py), [routes/publications.py](../../backend/app/routes/publications.py), [PublicationModal.jsx](../../frontend/src/components/PublicationModal.jsx), [Catalog.jsx](../../frontend/src/pages/Catalog.jsx)) | Parcial | [test_publications.py](../../tests/test_publications.py), [test_publication_play.py](../../tests/test_publication_play.py) | Faltam despublicar sem apagar, "não remixável", "não listado" (acesso só por link) e classificação de conteúdo. Moderação automatizada de vitrine é **fora de escopo**: o servidor é privado. |
| A10 | **Cartão de publicação** (título, descrição, `advancedDescription`, capa `WORLD_COVER` recomendada 1280×720, tags, trailer MP4/MOV/WebM ≤ 250 MB, link Discord) | API oficial `EditableWorld`, `CreateWorld`, agent-guide "Direct image upload flow" e "Trailer" | `_summary` da publicação tem `title`, `description`, `cover_image`, `tags`, `like_count` e versão ([publications.py:598](../../backend/app/publications.py)) | Parcial | Gerador de imagens local (ComfyUI) | Faltam: descrição longa, trailer local (vídeo do próprio jogo) e pré-visualização do cartão antes de publicar. |
| A11 | **Descoberta** (Discover, Home personalizada, busca, perfil, bookmarks, avaliações, origem dos cliques) | API oficial `/analytics/sources` (grupos home, discover, search, links, profile), comunitária `modding` ("Browse mods abre Discover", "Bookmarked Mods") | Local: filtros e curtidas no catálogo ([publications.py:177](../../backend/app/publications.py)). **Ponte externa:** índice próprio da listagem pública do voyage.io com busca e gênero deduzido ([voyage_index.py](../../backend/app/voyage_index.py), [voyage_catalog.py](../../backend/app/voyage_catalog.py), `/api/publications/voyage/search`, `/api/mods/voyage/search`, páginas `/catalog/voyage` e `/catalog/mods`) | Parcial (local) + Ponte externa | [test_voyage_index.py](../../tests/test_voyage_index.py) | Local: bookmarks ("salvar para depois") e ordenação por recência, curtidas e jogadas. A descoberta do voyage.io continua só como vitrine de referência. |
| A12 | **Autoria colaborativa** | API oficial: "World operations remain owner-only, including for developers". O Studio é uma "live room" que atualiza clientes conectados (`PUT /worlds/{id}` "update connected Studio clients") | Cenário: dono ou admin (`_managed` em [scenarios.py](../../backend/app/routes/scenarios.py)). Mods: `_can_edit` só para dono ou admin ([mods.py:357](../../backend/app/mods.py)). Aventuras compartilhadas para **jogar** ([access.py](../../backend/app/access.py), [ShareModal.jsx](../../frontend/src/components/ShareModal.jsx)) | Parcial (paridade com o contrato oficial: só o dono edita) | — | Não existe convite de coautor no contrato oficial. A paridade mínima é "só o dono", que já temos. Se quisermos ir além: papel "editor" por cenário, com conflito resolvido por ETag (A4). |
| A13 | **Limites** (tamanho por campo e seção, contagem de triggers, mundo inteiro ≤ 12,5 M de caracteres em JSON compacto, upload ≤ 5 MiB, Usage de IA do plano pago, limite diário de música 200/dia, request ≤ 64 MiB, rate limit de chamadas caras) | Comunitária `appendix/size-limits`; API oficial `/usage`, agent-guide "Mutation and failure rules" | `world.MAX_CHARS = 120_000` ([world.py:107](../../backend/app/sim/world.py)) e teto por lista em `_LIST_SECTIONS` (itens 200, traços 80, regiões 60…). Orçamento de imagens local ([image_budget.py](../../backend/app/image_budget.py)) | Parcial (limites próprios, não os do Voyage) | — | Nossos limites são locais e menores, o que é aceitável. A importação deve **dizer** o que excedeu em vez de falhar inteira (hoje `voyage_creator.adapt` lança 422 "Este mundo excede o formato local", [voyage_creator.py](../../backend/app/voyage_creator.py) no fim de `adapt`). |
| A14 | **Atualização de saves quando o mundo muda** | Agent-guide: "Production updates older worlds automatically when they open"; atualizar a versão do motor impede ambientes antigos de jogar. Comunitária `appendix/entities` ("Updating an older world": ids reescritos). **Para saves em andamento recebendo conteúdo novo do autor, não há fonte oficial pública.** | O mundo é **copiado** para `sim["world"]` quando a aventura nasce ([adventures.py:199](../../backend/app/routes/adventures.py), `world.install` [world.py:562](../../backend/app/sim/world.py)). Editar o cenário depois não altera saves. Existe reaplicação manual: `POST /api/adventures/{id}/sim/world` ([sim.py:1223](../../backend/app/routes/sim.py)), que mescla tabelas e cria só o que falta. Mods: aplicar "não toca no save" ([test_mods.py](../../tests/test_mods.py) `test_apply_does_not_touch_the_save_and_reapply_is_stable`). Publicação: o snapshot não acompanha a origem | Parcial | [test_sim_world.py](../../tests/test_sim_world.py) `test_apply_world_to_a_running_adventure`, `test_reinstall_merges_tables_and_skips_same_trigger_without_id` | Botão "atualizar este save para a versão N do mundo" com prévia do que entra. A regra (cria o que falta, não sobrescreve o estado) fica documentada. Teste: uma aventura criada na v1 recebe a missão nova da v2 sem perder progresso. |
| A15 | **Edição de entes** (NPC, local, item…) no Studio e no jogo, com id estável e renomear sem quebrar referências | Comunitária `appendix/entities` ("id … does not change when the record is renamed"); API oficial `POST /entities` | No **mundo**: linhas sem id estável (missão, facção e arco têm `id` opcional, `_ID = ^[a-z0-9_-]{1,40}$`, [world.py:108](../../backend/app/sim/world.py)). NPCs e locais são **story cards** (título como chave) ([routes/cards.py](../../backend/app/routes/cards.py)). No **jogo**: edição de cards, enriquecer, regenerar, retrato, chat com NPC; o painel `sim` edita ator, traços, equipamento, missões, gatilhos, facções, arcos e eventos ([routes/sim.py](../../backend/app/routes/sim.py)) | Parcial | — | Id estável para todo registro do mundo (local, NPC, item, missão), com referências por id. Teste: renomear um NPC não quebra `map.links` nem gatilhos. |
| A16 | **Playtest hospedado** (1 a 4 testadores de IA, 10/25/50/100 turnos, relatório por trigger) | API oficial `/playtests*` (piloto com allowlist, cobra Usage ou Credits) | [tests/test_voyage_playthrough.py](../../tests/test_voyage_playthrough.py) e [benchmark](../../benchmark) (scripts, não produto) | Ausente (como produto) | LLM local | Rodar N turnos automáticos num rascunho congelado com o narrador local e gerar o relatório "gatilho disparou ou não". |
| A17 | **Dev, teste, import e export local** (baixar o JSON do rascunho, colar de volta, validador offline, espelho local) | Guia comunitário `build-a-world-with-an-ai-agent`; API oficial `GET /worlds/{id}` | Exportar o mundo nativo: copiar o JSON do editor (A2). Baixar o JSON integral do Voyage: `VoyageStudioCatalog` "Baixar JSON integral". Importar o Voyage para o formato nativo: `POST /api/scenarios/creator/voyage/worlds/{id}/import` ([test_world_creation_and_dialogue.py](../../tests/test_world_creation_and_dialogue.py) `test_creator_import`). **Importar um arquivo V38 local sem chave: ausente** | Parcial | — | `POST /api/scenarios/world/import-file` recebe o JSON V38 (`{world:{initialGameState}}` ou `initialGameState` puro) e usa o mesmo `voyage_creator.adapt`, sem rede. Exportar o cenário inteiro (cards, starts e `world_config`) num arquivo nativo reimportável, com teste de ida e volta. |
| A18 | **Mídia do Studio** (gerar retrato de NPC, local, área, item e mapa de região; upload com moderação; música gerada ou enviada; trailer; vídeo a partir do save) | API oficial `/images/*`, `/uploads*`, `/music`, `/trailer*`, `/saves/{id}/videos` | Imagens locais (ComfyUI): retratos e cenas ([image_client.py](../../backend/app/image_client.py), [npc_assets.py](../../backend/app/npc_assets.py), `world_map` com imagem de local, `POST /adventures/{id}/map/locations/{card}/image`). Vídeo e clipe de cena ([sceneClip.js](../../frontend/src/sceneClip.js)). **Música: ausente** | Parcial | GPU local, com aceleração opcional no Colab | Gerar imagem por entidade **no editor do mundo**, antes de jogar. Música é outra linha (B30). |
| A19 | **Analytics de criador** (retenção, profundidade de sessão, origem) e **feedback de jogadores** com reprodução | API oficial `/analytics*`, `/feedback*` | [stats.py](../../backend/app/stats.py) (estatística local) | Plataforma / Parcial | Publicações e consentimento para feedback | Medir sessões por versão e deixar o autor abrir um replay explicitamente compartilhado por quem reportou o problema. |

---

## 3. Matriz B: famílias do formato de mundo V38

Uma linha por entrada do índice comunitário (73), agrupadas pela aba do Studio. "Componente" é o nome sob `entities[id].components` (guia oficial). As colunas de nosso lado apontam o campo nativo em [sim/world.py](../../backend/app/sim/world.py) (doc no topo do arquivo), o leitor de importação [voyage_creator.py](../../backend/app/voyage_creator.py) (`adapt`) e o de mod [voyage_mod.py](../../backend/app/voyage_mod.py) (`adapt`).

Legenda da coluna **Import**: **M** = entra pelo import de mundo (`voyage_creator.adapt`); **D** = entra pelo import de mod (`voyage_mod.adapt`); **–** = é descartado e contado em `skipped`, ou é ignorado sem aviso.

### 3.1 Aba World (conteúdo)

| # | Seção / componente | Fonte comunitária | Equivalente nativo | Grau | Import | Perda na conversão | Aceitação |
|---|---|---|---|---|---|---|---|
| B1 | `storySettings` (worldBackground ≤ 5 000, questGenerationGuidance ≤ 5 000) | `world/storySettings` | `scenario.plot_essentials` + `summary_focus` | Parcial | M (só worldBackground), D | `questGenerationGuidance` é perdido: não há geração dinâmica de missões guiada | Campo nativo de orientação de missões, lido pelo gerador de missões |
| B2 | `worldLore` / `WorldLore` (recuperado por busca semântica, nunca mostrado ao jogador) | `world/worldLore` | Story card tipo `other` com gatilho pelo **título** (palavra-chave), [context_builder.py](../../backend/app/context_builder.py) + [memory/triggers.py](../../backend/memory/triggers.py) | Parcial | M (vira card), D (vai para `plot_essentials` ou card) | A recuperação vira palavra-chave em vez de semântica. O texto fica visível ao dono no painel | Recuperação por embedding para cards marcados como "lore" (já existe [memory/retrieval.py](../../backend/memory/retrieval.py) para memórias) |
| B3 | `storyStarts` / `StoryStart` (≤ 101, `authoredOpening` ≤ 64 000, party inicial, `startingQuests`) | `world/storyStarts` | `scenario.story_starts` (título e texto) | Parcial | M (título + `storyStart` ou descrição; > 30 → erro 422) | Local inicial, itens da party, `startingQuests`, `authoredOpening` estruturado | Start nativo com local, itens e missões iniciais |
| B4 | `premadeCharacters` / `PremadeCharacter` (≤ 100, traços ≤ 40, retrato, voz) | `world/premadeCharacters` | `premade_characters` ([sim/premade.py](../../backend/app/sim/premade.py)) | Parcial | M (nome e descrição) | Atributos, traços, itens, retrato e `worldVoiceId` | Import leva traços e atributos quando os nomes batem com `traits` |
| B5 | `npcs` / `NPC` (≤ 8 000 cada; local/área atual, retratos nomeados, tipo, facção, voz) | `world/npcs` | Story card `character` + ficha (`sheet`), retrato ([npc_assets.py](../../backend/app/npc_assets.py)), vida dos NPCs ([sim/npc_sim.py](../../backend/app/sim/npc_sim.py)) | Parcial | M (nome + descrição) | `currentLocation`/`currentArea`, `hiddenInfo`, personalidade, facção, tipo e retratos | O import preenche ficha e localização. Teste com NPC posicionado |
| B6 | `factions` / `Faction` (basicInfo e hiddenInfo ≤ 4 000) | `world/factions` | `factions` ([sim/society.py](../../backend/app/sim/society.py)), estágios `faction_stages` | Equivalente (conteúdo) / Parcial (segredo) | M (nome + descrição) | `hiddenInfo` é descartado | Levar `hiddenInfo` para o campo secreto que já existe para o narrador |
| B7 | `realms` / `Realm` | `world/realms` | `realms` ([sim/realms.py](../../backend/app/sim/realms.py)) | Equivalente | M | Só nome e descrição | — |
| B8 | `regions` / `Region` (célula x,y, `initialKnown`, mapa de região) | `world/regions` | `regions` ([sim/creatures.py](../../backend/app/sim/creatures.py) `normalize_region`: nível de NPC por região) | Parcial | M (nome + descrição) | Grade x/y, imagem de mapa, conhecido no início | Grade de regiões no mapa nativo ([world_map.py](../../backend/app/world_map.py)) |
| B9 | `locations` / `Location` (x,y em km dentro da região, `areas`, imagem de abertura, oculto) | `world/locations` | Story card `location` + `map.links` (from/to, `hidden`, `one_way`) + áreas no `sheet` | Parcial | M (card + áreas na ficha) | Coordenadas, região-mãe e imagens. As ligações do mapa **não** são geradas | Gerar `map.links` por proximidade x,y ao importar |
| B10 | `unassignedAreas` / `Area` sem local (o Voyage recusa salvar) | `world/unassignedAreas` | Não existe área solta: a área vive no `sheet` do local | Equivalente por construção | – (ignorado) | — | — |
| B11 | `itemTypes` / `ItemDefinition` (nome ≤ 120, descrição ≤ 4 000, imagem) | `world/itemTypes` | `items` ([sim/gear.py](../../backend/app/sim/gear.py)), até 200 | Parcial | M (name, description, value, slot, category, tier), D (vira card) | Imagem, efeitos e campos fora dos 4 copiados | — |
| B12 | `quests` / `Quest` + `Objective` (começam ocultas) | `world/quests` | `quests` com `stages` ([sim/quests.py](../../backend/app/sim/quests.py)) | Equivalente (estrutura) | M (título, status, descrição, objetivos, xp) | `questSource` vira descrição se faltar texto | [test_voyage_playthrough.py](../../tests/test_voyage_playthrough.py) já cobre a entrega com pagamento único |
| B13 | `arcs` / `Arc` (sem UI no Studio; gera trigger `story`) | `world/arcs` | `arcs` ([sim/story.py](../../backend/app/sim/story.py)), rotas `/sim/arcs` | Parcial | – (`skipped["Arc"]`) | O arco inteiro | Mapear premissa → arco nativo |
| B14 | `narrativeEvents` / `NarrativeEvent` (fica ativo até o desfecho) | `world/narrativeEvents` | `events` ([sim/story.py](../../backend/app/sim/story.py)), `/sim/events/{id}/start` | Parcial | – | O evento inteiro | Mapear para `events` |
| B15 | `npcTypes` / `NPCType` (resposta a tipos de dano, ≤ 8 000) | `world/npcTypes` | `npc_types` ([sim/creatures.py](../../backend/app/sim/creatures.py)), tipos de dano em gear/rules | Parcial | M (nome + descrição) | Resistências e fraquezas por tipo de dano | — |
| B16 | `worldVoices` / `WorldVoice` (`voiceTag` do elenco curado, `speed`, `effects`, exposto na criação) | `world/worldVoices`, apêndice `voice-catalog`; guia oficial "Game modes and world voices" | Voz por card (`voice`, [routes/cards.py](../../backend/app/routes/cards.py)), clonagem ([VoiceCloneModal.jsx](../../frontend/src/components/VoiceCloneModal.jsx)), servidor de voz local ([voice_server](../../voice_server)) | Parcial | – | Biblioteca de vozes do mundo reutilizável | Seção nativa `voices` no mundo, referenciada por NPC e premade |

### 3.2 Aba Mechanics

| # | Seção | Fonte | Equivalente nativo | Grau | Import | Perda | Aceitação |
|---|---|---|---|---|---|---|---|
| B17 | `successLevelSettings` (obrigatória; faixas com `minScore`/`maxScore`, `prompt` e imagem; `firstSuccessfulTierId`) | `mechanics/successLevelSettings` | `success_levels` sobre 8 faixas fixas ([sim/outcomes.py:13](../../backend/app/sim/outcomes.py), `FIRST_SUCCESS="mixed"`) | Parcial | – | Faixas do autor viram as 8 fixas: número e limites não se conservam | Aceitar N faixas arbitrárias |
| B18 | `relationshipStages` (nomes e faixas do vínculo) | `mechanics/relationshipStages` | `relationship_stages` `[{name, min}]` sobre 0–100 | Equivalente | – | Não é importado | Mapear no import |
| B19 | `attributeSettings` (nomes, modificadores, escala de recursos) | `mechanics/attributeSettings` | `attribute_names` (renomeia) + pacotes d20/d100 ([sim/packs](../../backend/app/sim/packs)) | Parcial | – | O conjunto de atributos é fixo pelo pacote | — |
| B20 | `resourceSettings` / `Resource` (exatamente um `isHealth`; inicial, máximo, cor, recarga) | `mechanics/resourceSettings` | `resources` (até 8, [sim/gear.py](../../backend/app/sim/gear.py)) + vida nativa | Parcial | M (recursos ≠ vida; linha copiada crua), D (sem `maxValue` → card) | Cor da barra. O recurso de vida usa o nativo | — |
| B21 | `skills` / `Skill` (≤ 250, ligada a 1 atributo) | `mechanics/skills` | Perícias do pacote + `skill_settings` ([sim/society.py](../../backend/app/sim/society.py)) | Parcial | M (vira card `skill`), D (card) | A perícia não vira regra, só texto ao narrador | Perícias do mundo como regra |
| B22 | `skillSettings` (custos de XP, chance de aprender, teto) | `mechanics/skillSettings` | `skill_settings` | Parcial | – | Não é importado | Mapear os campos que existem |
| B23 | `progressionSettings` (XP, pontos, picks de traço, títulos) | `mechanics/progressionSettings` | `level_progression` ([sim/progress.py](../../backend/app/sim/progress.py) `DEFAULTS`) | Equivalente (conceito) | – | Não é importado | Mapear |
| B24 | `traits` / `Trait` + `traitCategories` (raça, classe, antecedente; limites por categoria; ≤ 6 000 por texto) | `mechanics/traits`, `mechanics/traitCategories` | `traits`, `trait_categories` (até 10) ([sim/traits.py](../../backend/app/sim/traits.py)) | Parcial | M (nome, descrição e categoria por nome), D (card + marca) | Capacidades concedidas (itens, perícias, habilidades) e picks de nível | — |
| B25 | `abilities` / `Ability` (≤ 1 500; pré-requisitos; modifica a rolagem) | `mechanics/abilities` | `powers` com recarga ([sim/traits.py](../../backend/app/sim/traits.py)), `power_learning` ([sim/learning.py](../../backend/app/sim/learning.py)) | Parcial | M (nome + descrição → `powers`), D (card) | Pré-requisitos e modificadores | — |
| B26 | `combatSettings` (XP de combate, cura diária de NPC, tipos de dano) | `mechanics/combatSettings` | [sim/combat.py](../../backend/app/sim/combat.py) (constantes) | Parcial | – | Tudo | Expor como seção do mundo |
| B27 | `death` (permanente, retorno, fim da party; ≤ 4 000) | `mechanics/death` | `death` ([sim/ending.py](../../backend/app/sim/ending.py), [death_rules.py](../../backend/app/death_rules.py)) | Equivalente | M (cópia crua de `state.death`) | Campos desconhecidos são normalizados | — |
| B28 | `endGame` (texto para vitória, derrota e neutro; par com `win-game`/`lose-game`/`end-game`) | `mechanics/endGame` | `end_game` + `/sim/ending` | Equivalente (conceito) | – | Não é importado | Mapear |
| B29 | `itemSettings` (moeda, categorias, slots, itens iniciais, tiers) | `mechanics/itemSettings` | `item_settings` (slots) + `shops` | Parcial | M (só `itemSlots`) | Moeda, tiers e itens iniciais | — |
| B30 | `triggerDefinitions` / `TriggerDefinition` + `QuestTrigger` (≤ 5 condições, ≤ 10 efeitos; mecânicos ≤ 4 000, semânticos ≤ 500; condições `story`/`action` avaliadas por IA; campo `script` em JavaScript) | `mechanics/triggerDefinitions`, apêndice `scripting-patterns` | `triggers` `{id, when, apply, recurring}` ([sim/triggers.py](../../backend/app/sim/triggers.py), [sim/quests.py](../../backend/app/sim/quests.py)); condição `semantic` com source story/action | Parcial | M: só condições `story`/`action`, e efeitos `item-add/remove`, `player-experience add`, `quest-init/accept/plan/complete/progress/objective-complete`, `write-boolean set`, `story`; qualquer outra condição ou efeito descarta **o gatilho inteiro**. D: condições e efeitos mapeados em `_clause`/`_effect`, gatilho com `script` é descartado, mantém o gatilho se sobrar ≥ 1 efeito | O índice tem cerca de 90 valores de tipo (`npc-health`, `party-location`, `time-of-day`, `location-move`, `music-track-set`, `read/write-number/string/array`…). O script em **JavaScript** não roda: o nosso sandbox é **Python** ([scripting.py](../../backend/app/scripting.py)) e não há tradução | Tabela tipo-a-tipo no próprio teste: cada valor do enum do índice marcado como suportado ou descartado. Meta: condições mecânicas `player-level`, `party-location`, `player-item`, `quest-status` e `time-of-day` |

### 3.3 Aba AI (`aiInstructions` por tarefa)

O Voyage guarda orientação **por tarefa** (`aiInstructions.<tarefa>.{seções…, custom}`) com limites por chave e por tarefa. Nós temos **um** texto: `ai_instructions` do cenário e da aventura, mais `narrator` e `game_modes[].instructions`.

| # | Tarefa | Equivalente nativo | Grau | Import |
|---|---|---|---|---|
| B31 | `aiInstructions` (regras gerais de mescla) | `ai_instructions` + `world.narrator_block` ([world.py:216](../../backend/app/sim/world.py)) | Parcial | D (todas as tarefas concatenadas em `append.ai_instructions`, até o orçamento: "instruções além do limite") |
| B32 | `generateStory` (narração do turno) | Prompt principal ([game_engine.py](../../backend/app/game_engine.py), [context_builder.py](../../backend/app/context_builder.py)) | Parcial | D (concatenado) |
| B33 | `generateInitialStart` | Abertura por story start | Parcial | – |
| B34 | `generateActionInfo` (possível? dificuldade? perícia? impacto) | [action_check.py](../../backend/app/action_check.py), [sim/intent.py](../../backend/app/sim/intent.py) | Parcial | – |
| B35 | `generateNPCIntents` | Vida e intenção dos NPCs ([npc_life.py](../../backend/app/npc_life.py), [sim/npc_sim.py](../../backend/app/sim/npc_sim.py)), `game_modes[].npc_instructions` | Parcial | D (concatenado) |
| B36 | `generateNPCUpdates` (relação, entrar e sair da party) | [npc_bonds.py](../../backend/app/npc_bonds.py), [npc_feelings.py](../../backend/app/npc_feelings.py), [sim/party.py](../../backend/app/sim/party.py) | Parcial | – |
| B37 | `generateNewNPC`, `generateNPCDetails` | [npc_profile.py](../../backend/app/npc_profile.py), `assistant.generate_single_card` | Parcial | – |
| B38 | `generateCharacterBackground` | Criação do protagonista ([StartingCharacter.jsx](../../frontend/src/components/StartingCharacter.jsx), `assistant.bind_protagonist`) | Parcial | – |
| B39 | `generateDialogue`, `generateConversationStarters`, `generateNpcChatSummary` | Chat com NPC (`/cards/{id}/chat`, [routes/cards.py](../../backend/app/routes/cards.py)) | Parcial (sem sugestão de abertura) | – |
| B40 | `generateLocationDetails`, `generateRegionDetails` | Locais gerados no mapa (`/map/locations`, [world_map.py](../../backend/app/world_map.py)) | Parcial | – |
| B41 | `generateEncounters` | `encounters` ([sim/travel.py](../../backend/app/sim/travel.py)) | Parcial | – |
| B42 | `generateItemGenerationAndUsage` (chave JSON `ItemGenerationAndUsage`) | [item_meta.py](../../backend/app/item_meta.py), `/sim/items/enrich` | Parcial | – |
| B43 | `generateLearnedAbilities` | `power_learning` ([sim/learning.py](../../backend/app/sim/learning.py)) | Parcial | – |
| B44 | `summarization` (o que a memória não pode perder) | `summary_focus` + [memory/summarizer.py](../../backend/memory/summarizer.py) | Equivalente (conceito) | – |
| B45 | `imagePromptConfiguration` (direção de arte por tipo: NPC, local, área, região, item) | `image_style` do cenário + `image_loras` (até 4) ([world.py:111](../../backend/app/sim/world.py)) | Parcial (um estilo só, não por tipo) | – |

**Aceitação do grupo AI:** o `world_config` aceita `ai_instructions: {tarefa: texto}` para as tarefas que já existem no motor (story, intents, npc_updates, dialogue, summary, location, encounter, item, image por tipo). Cada uma entra só no prompt da sua tarefa, e o import de mod deixa de concatenar tudo num bloco.

### 3.4 Aba Other

| # | Seção | Equivalente nativo | Grau | Import | Nota |
|---|---|---|---|---|---|
| B46 | `narratorStyle` (≤ 2 000) | `narrator` | Equivalente | M, D | — |
| B47 | `gameModes` / `GameMode` (instruções, `npcIntentInstructions`, `difficulty`, `askTheNarratorPrompt`) | `game_modes` + `default_mode` ([world.py:47](../../backend/app/sim/world.py), `DIFFICULTY`) | Equivalente (menos `askTheNarratorPrompt`) | M (nome, descrição, instruções) | O import perde `difficulty` e `npcIntentInstructions`. O setup público (`import-setup`) usa o nome do modo como dificuldade |
| B48 | `characterCreationSettings` | `character_creation.custom_allowed` | Parcial | M (só `customizationEnabled`) | — |
| B49 | `randomNames` (pools do botão aleatório) | — | Ausente | – | — |
| B50 | `nameFilterSettings` (nome → substitutos) | `replacements` do mod ([mods.py](../../backend/app/mods.py) `_normalize_replacements`) | Equivalente (só via mod) | D | Aceitar também no `world_config` |
| B51 | `authorSeeds` (tom de escrita de NPC) | — | Ausente | – | — |
| B52 | `characterArchetypes` | — | Ausente | – | — |
| B53 | `locationArchetypes`, `regionArchetypes` | — | Ausente | – | Podem virar texto em B40 |
| B54 | `encounterElements` | `encounters` | Parcial | – | — |
| B55 | `locationSettings` (tamanho de região, raios, distâncias, geração em jogo) | `location_settings` ([sim/travel.py](../../backend/app/sim/travel.py)) | Parcial | – | — |
| B56 | `tipSettings` (dicas periódicas; desligadas por padrão) | — | Ausente | – | Baixa prioridade |
| B57 | `otherSettings` (escala de vida de NPC; abrir em **Visual Novel Mode**) | Modo visual novel existe: rota `/adventures/:id/novel` ([VisualNovel.jsx](../../frontend/src/pages/VisualNovel.jsx)). Escala de vida via `DIFFICULTY` | Parcial | – | O mundo não pode escolher abrir em VN por padrão |
| B58 | `gameplayMusicSettings` (famílias de faixas, cues, criação de personagem) | — | Ausente | – | Música local: geração ou arquivos do autor; triggers `music-track-set/clear` |
| B59 | `characterCreationMusic` | — | Ausente | – | — |
| B60 | `imageModelSource` (modelo de imagem **só do editor**) | Biblioteca de modelos local ([model_library.py](../../backend/app/model_library.py), [ScenarioLoras.jsx](../../frontend/src/components/ScenarioLoras.jsx)) | Equivalente (local) | – | — |

### 3.5 Mods e apêndices

| # | Entrada | Uso nesta matriz |
|---|---|---|
| B61 | `mods/modding` | Linha A8 |
| B62 | `appendix/entities` (armazém de entidades, ids globais, `Order`, `Template`, `Archived`, filhos aninhados) | A15. Nosso formato é **listas por seção**, sem armazém de entidades e sem id global. É a maior diferença estrutural |
| B63 | `appendix/size-limits` | A13 |
| B64 | `appendix/scripting-patterns` (JavaScript em triggers) | B30: sem equivalente de linguagem. Nós temos hooks Python de entrada, contexto e saída por aventura ([scripting.py](../../backend/app/scripting.py), [routes/adventure_scripts.py](../../backend/app/routes/adventure_scripts.py)), que é outro modelo |
| B65 | `appendix/ai-advanced-techniques` | Orientação de escrita, não formato |
| B66 | `appendix/voice-catalog` | B16 |
| B67 | `appendix/methodology` | Seção 1 |

As 73 entradas do índice são 66 seções de schema e 7 páginas. As 66 seções estão em B1–B60: algumas linhas agrupam mais de uma (B24 tem `traits` e `traitCategories`; B30 tem triggers e `QuestTrigger`; B37, B39, B40 e B53 juntam tarefas ou arquétipos irmãos). As 7 páginas estão em B61–B67. Conferido por script em 2026-12-10: nenhum `section` de `sections.json` falta neste arquivo.

---

## 4. Onde a conversão perde dados

Toda conversão do Voyage para o nativo é **com perda** e de mão única: não exportamos de volta para V38.

1. **Importar mundo pela Creator API** (`voyage_creator.adapt`, [voyage_creator.py](../../backend/app/voyage_creator.py)):
   - O armazém de entidades com ids vira listas e cards indexados por nome. Os ids somem, exceto nas missões (que viram `v-<sha256[:24]>`) e nos gatilhos (que mantêm o id da entidade).
   - Componentes sem nome, `Arc`, `NarrativeEvent`, `WorldVoice` e `Resource` de vida são contados em `skipped`. A resposta devolve `skipped`, mas a UI do [VoyageStudioCatalog.jsx](../../frontend/src/components/VoyageStudioCatalog.jsx) não detalha o que se perdeu.
   - Um gatilho com qualquer condição mecânica ou efeito fora da lista curta é descartado **inteiro**.
   - Entidades `Archived` são ignoradas.
   - Mais de 30 story starts, ou um erro em `world.validate`, aborta **tudo** com 422. Não há importação parcial.
   - Ficam de fora: coordenadas, imagens (todas as URLs do CDN do Voyage), `hiddenInfo`, `aiInstructions` por tarefa, `successLevelSettings`, `relationshipStages`, `progressionSettings`, `skillSettings`, `combatSettings`, `endGame`, música, arquétipos, seeds, `randomNames`, `tipSettings`, `otherSettings` e `imagePromptConfiguration`.
2. **Importar mod** (`voyage_mod.adapt`): lê `GET /mods/{id}/changes?publishedVersion=N` e só considera arquivos **adicionados**. Um arquivo `removed` não conta, e a semântica "o mod muda ou remove registros do mundo" se perde. Instruções e lore têm orçamento de tamanho. Itens, perícias, habilidades e traços viram **cartas de texto**, não regras. `summary(skipped)` mostra o que ficou de fora na tela.
3. **Setup público** (`voyage_catalog.read_setup` + `POST /api/scenarios/world/import-setup`): abre o voyage.io num navegador headless como convidado e lê só os rótulos visíveis de modos, starts e personagens. Com `expand=true`, um LLM **reinventa** locais e NPCs a partir desses rótulos. É material novo inspirado no original, não conversão.
4. **Baixar JSON integral** (botão em [VoyageStudioCatalog.jsx](../../frontend/src/components/VoyageStudioCatalog.jsx)) **não perde nada**, mas o arquivo não roda no nosso motor sem passar por (1).
5. **Legado AI Dungeon** (`.zip`): ida e volta sem perda no formato do backup ([test_v9_importer.py](../../tests/test_v9_importer.py)). Não tem relação com o Voyage.

**Aceitação geral:** toda importação devolve um relatório por seção ("entrou N, descartado M, motivo") que a UI mostra antes de gravar. Nenhuma importação aborta inteira por causa de um excesso que dá para cortar.

---

## 5. Edição JSON vs editor visual

| Aspecto | Voyage (Studio) | Nosso | Regra a manter |
|---|---|---|---|
| Fonte da verdade | O documento V38 (`initialGameState`). A alternância JSON e as abas visuais editam o mesmo objeto. A API oficial exige o documento **inteiro** no `PUT` | O texto JSON em [WorldConfigEditor.jsx](../../frontend/src/components/WorldConfigEditor.jsx). O [WorldEntitiesEditor.jsx](../../frontend/src/components/WorldEntitiesEditor.jsx) reescreve esse texto com `JSON.stringify(config, null, 2)` a cada mudança | Uma só fonte: o JSON. O visual é uma projeção dele |
| Campos que o visual não conhece | São preservados (o visual edita componentes, e o documento mantém tudo) | São preservados: o visual faz `{...row, ...patch}` e não apaga chaves desconhecidas. Comentários e formatação do texto **não** sobrevivem a uma edição visual, porque o texto é re-serializado | Avisar que a formatação manual é refeita |
| Ordem | Componente `Order` e `PATCH /order`. A ordem das chaves de `entities` não importa | Ordem do array | — |
| Ids | Servidor gera 8 caracteres `[A-Za-z0-9_-]`. Renomear não muda o id | Sem id na maioria das linhas. Missão, facção, arco e evento aceitam `id` opcional | Ver A15 |
| JSON inválido | Recusado com caminho e mensagem (`ValidationIssue`) | O visual some (`return null`) se uma linha não for objeto. O `PUT` recusa com 422 e até 8 erros | O visual deve mostrar "corrija o JSON" em vez de sumir |
| Segredos | `hiddenInfo` não chega ao jogador | "Quem joga não vê este JSON; os segredos só chegam ao narrador e ao painel do dono" ([test_sim_world.py](../../tests/test_sim_world.py) `test_public_sim_hides_world_text`, [test_starter_worlds.py](../../tests/test_starter_worlds.py) `test_world_json_stays_hidden_from_other_players`) | Equivalente |

---

## 6. Material próprio vs serviços externos

Para **substituir integralmente** o Voyage, o que conta é o que roda sem rede e sem conta Latitude.

| Classe | Exemplos no repo | Precisa do Voyage? | Status para "substituir" |
|---|---|---|---|
| **Autoria própria, local** | Cenário, `world_config`, editor, assistente, mods locais, publicações locais, mundos iniciais ([starter_worlds](../../backend/app/starter_worlds): `cinzas_de_varra`, `estacao_helio_9`, `sertao_das_sete_luas`) | Não | É o caminho principal |
| **Importar o que o usuário possui** | Creator API: os mundos e mods do próprio usuário, com chave dele (`sk-voyage-v1-…`). O contrato oficial é owner-only, e o rascunho de outro criador "is never readable" | Sim, chave e rede | É ponte, opcional. Só leitura. Nunca grava no Voyage. A chave fica no servidor por usuário e não volta à tela ([VoyageKey.jsx](../../frontend/src/components/VoyageKey.jsx)) |
| **Ler o catálogo público de terceiros** | [voyage_index.py](../../backend/app/voyage_index.py) (lista e busca), `read_setup` (navegador headless no voyage.io), import de mod publicado de outro autor via `publishedVersion` | Sim | Serviço externo. Serve para descobrir e se inspirar, não substitui nada. O importador já cria um mod privado, conforme `test_key_is_saved_per_user_and_import_creates_a_private_mod`. Registrar origem e permissão de redistribuição antes de disponibilizar no catálogo compartilhado |
| **Mídia gerada pelo Voyage** | URLs `npc_portraits/…`, `location_images/…`, `region_maps/…`, `item_images/…` no JSON | Sim (CDN) | Ao importar, **não** hotlinkar. Regenerar localmente (ComfyUI) ou deixar vazio |
| **Fonte comunitária** | api.unofficial.voyage (schema, validador `POST /validate`) | Não é o Voyage | Referência de formato, usada só nesta pesquisa. O app não deve depender dela em tempo de execução |

O projeto já dispõe de catálogo de personagens e de preparação com referências pessoais ou públicas. Esse material próprio pode ser associado ao elenco e à arte em uma instância local. Colab é um recurso opcional de inferência. [Catálogo de personagens](../../backend/app/character_catalog.py) · [Referências](../../backend/app/catalog_sources.py)

---

## 7. AI Dungeon legado ≠ Voyage

| | AI Dungeon (legado) | Voyage |
|---|---|---|
| Unidade | Aventura e cenário com story cards (`keys` → gatilho de texto), memory e author's note | Mundo V38: `initialGameState` + `entities` + componentes |
| Regras | Nenhuma (só texto). Scripts JS de input/context/output | World Engine: atributos, recursos, perícias, combate, missões, triggers determinísticos e semânticos |
| Nosso suporte | Import e export `.zip` ([importer.py](../../backend/importer.py), [exporter.py](../../backend/exporter.py)), scripts por aventura **em Python**, não JS ([scripting.py](../../backend/app/scripting.py)) | Matrizes A e B acima |
| Endpoint | — | `api.aidungeon.com/creator/v1` (o domínio é o mesmo da empresa, mas o produto é o Voyage) |

Atenção: nosso formato nativo nasceu do legado (story cards e `plot_essentials`) e cresceu com o motor `sim`. Uma linha "Equivalente" na matriz B quer dizer equivalente no **motor `sim`**, não nos cards do legado.

---

## 8. Dependências entre as linhas e ordem sugerida

1. **Id estável por registro** (A15, B62). Destrava a ida e volta, os mods que alteram ou removem registros (A8), as referências por id nos gatilhos (B30) e o reimport sem duplicar.
2. **Revisões do rascunho e versão do formato** (A6, A7). Destrava a atualização de saves por versão (A14) e o desfazer do assistente (A5).
3. **Import de arquivo V38 local, sem chave** (A17), com o relatório de perdas da seção 4. Destrava testes de paridade com mundos reais sem rede.
4. **`aiInstructions` por tarefa** (B31–B45) e **gatilhos mecânicos adicionais** (B30).
5. **Editor visual cobrindo todas as seções nativas** (A1), assistente editando o JSON (A5) e playtest local (A16).
6. Cartão e distribuição (A9, A10), bookmarks (A11) e música (B58, B59).

**Critério de "paridade suficiente" para substituir o serviço:** um autor cria do zero, só com recursos locais, um mundo com locais e áreas, NPCs posicionados, itens, missões com objetivos, gatilhos mecânicos e semânticos, modos de jogo, premades, regras de morte e finais. Ele valida, versiona, publica no catálogo local, aplica um mod, joga, atualiza o mundo e leva a mudança a um save existente, tudo sem chamar `voyage.io` nem `api.aidungeon.com`. Esse é um teste de aceitação proposto. A pesquisa executou partes desse fluxo com rede externa isolada. A jornada completa continua pendente.

---

## 9. Pendências e o que não foi verificado

- Não há fonte oficial sobre coautoria nem sobre saves em andamento recebendo a versão nova do mundo (seção 11). As linhas A12 e A14 se baseiam no contrato owner-only e na ausência de documentação.
- A revisão complementar consultou as notas de versão. V38 e a biblioteca de assets estão no arquivo principal. Exportação V39 e teste a partir de um save específico aparecem no canal beta de 9 de dezembro. [Corpus e versões](fontes.md)
- A capa recomendada diverge entre as fontes oficiais: 1280×720 no OpenAPI e no agent-guide, 1000×1000 na página de mídia da documentação.
- Não chamei nenhum endpoint autenticado da Creator API. Os formatos de resposta vêm do OpenAPI e do comportamento já testado em [test_voyage_mod.py](../../tests/test_voyage_mod.py) e [test_world_creation_and_dialogue.py](../../tests/test_world_creation_and_dialogue.py).
- Os limites da seção 3 vêm da fonte **comunitária**, que diz medi-los contra o motor a cada patch. Eles não estão no OpenAPI oficial.
- A contagem "cerca de 90 tipos" em B30 foi extraída do schema da página `triggerDefinitions` (valores literais), e inclui operadores (`add`, `set`, `toggle`…) além de tipos de condição e de efeito.

### 9.1 Conferência do importador e do exportador com o contrato público (11/12/2026)

> **Esta conferência não bastou.** Os documentos públicos descrevem o envelope e poucos exemplos, e o resto ficou como suposição. O validador real recusou as exportações feitas com essas suposições: ver a [seção 9.2](#92-conferência-com-o-validador-real-14122026), que corrige o que está abaixo.

Conferido contra o OpenAPI **Creator API 1.5.0-preview** e o guia do agente da mesma data, que descrevem o motor **V38 revisão 4**. Código: [voyage_creator.py](../../backend/app/voyage_creator.py), [voyage_export.py](../../backend/app/voyage_export.py), [voyage_version.py](../../backend/app/voyage_version.py). Testes: [test_voyage_contract.py](../../tests/test_voyage_contract.py).

Corrigido:

- `WorldVoice`: o nome da voz é `label`. `name` continua aceito na leitura.
- Registros sem `Order` passam a vir depois dos ordenados, e não antes.
- `NPCType` novo sai com as listas `vulnerabilities`, `resistances` e `immunities`. Um registro importado que já usa outra forma é mantido como veio.
- `Party` e `PlayerCharacter` são componentes do servidor: lidos sem aviso de "tipo desconhecido" e nunca escritos.
- Renomear um NPC acompanha o `properName` só quando ele era igual ao nome antigo.
- `Area` nova sai com `paths`. Registro novo leva o próprio `id` e, se for definição do mundo, `Template`.
- Etiquetas do mundo: no máximo 10, de até 25 caracteres cada. O corte é avisado.
- `heroesVersion` e `compatibilityRevision` são lidos e escritos (antes só o primeiro). As listas do formato antigo (`npcs`, `itemTypes`, `resourceSettings`…) viram registros na leitura. `data.savedVersion` serve de versão quando o documento não traz a sua.
- Um arquivo com `isMod` é importado como mundo, com aviso.

Os documentos **não descrevem**, e por isso continuam como suposição tirada dos arquivos reais e da fonte comunitária:

- os campos de cada componente além dos exemplos (nome, descrição e poucos outros);
- o componente `Objective` e os tipos de condição e de efeito dos gatilhos;
- todas as seções de configuração fora de `entities` (`itemSettings`, `death`, `successLevelSettings`, `aiInstructions`…);
- `isDefault` em `GameMode`;
- o ponto exato do documento onde ficam os marcadores de versão (lemos no estado, no mundo e em `engineVersion`).

`WorldVoice.instructions`, `effects` e `exposeInCharacterCreation` e o `advancedDescription` do mundo não têm lugar no formato daqui: ficam só no documento guardado e voltam intactos na exportação.

As seções que só existem neste jogo viajam no bloco `initialGameState.aidungeonLocal`, lugar em que o esquema aceita chaves extras. Mundo mais novo que a revisão conferida, ou sem versão declarada, é importado com aviso e sem perder os campos desconhecidos.

### 9.2 Conferência com o validador real (14/12/2026)

A conferência da seção 9.1 comparou o código com os documentos públicos. **Não foi suficiente.** O integrador enviou ao validador real do Voyage a exportação de dois mundos iniciais e a amostra de testes, e os três foram recusados: dezenas de erros de campo obrigatório e de tipo, e avisos de campo desconhecido em quase todo componente. Os nomes de campo que a seção 9.1 chamava de "suposição" estavam, em boa parte, errados.

Código: [voyage_schema.py](../../backend/app/voyage_schema.py) (o esquema reconstruído e o conferidor local), [voyage_export.py](../../backend/app/voyage_export.py), [voyage_creator.py](../../backend/app/voyage_creator.py), [export_v38_samples.py](../../tools/export_v38_samples.py). Testes: [test_voyage_schema.py](../../tests/test_voyage_schema.py), [test_voyage_world_format.py](../../tests/test_voyage_world_format.py), [test_voyage_export.py](../../tests/test_voyage_export.py).

**De onde vem cada entrada do esquema.** `voyage_schema.py` guarda as 29 seções do topo e 24 componentes, 444 entradas ao todo. Cada uma diz a origem:

| Marca | Significa | Conta como dito pelo validador |
|---|---|---|
| `mensagem` | uma mensagem de erro do validador deu o nome e o tipo | sim |
| `aceito` | enviamos o campo e o validador não reclamou | sim |
| `contrato` | está no OpenAPI público, o validador não falou dele | não |
| `suposto` | só os arquivos reais ou a fonte comunitária | não |

Um campo só é obrigatório no esquema se uma mensagem do validador o cobrou. O conferidor local (`voyage_schema.check`) devolve os mesmos erros que o validador deu para os três documentos de referência. Ele **não substitui** o validador: só sabe o que as respostas mostraram.

**O que o validador mostrou** (e a seção 9.1 não tinha como saber):

- 23 seções do topo são obrigatórias, com forma fixa: `mods`, `skillSettings`, `successLevelSettings`, `attributeSettings`, `combatSettings`, `locationSettings`, `itemSettings`, `otherSettings`, `progressionSettings`, `tipSettings`, `encounterElements`, `characterCreationSettings`, `randomNames`, `gameplayMusicSettings`, `relationshipStages`, `death`, `endGame`, `aiInstructions`, `nameFilterSettings`, `authorSeeds` e os três arquétipos. A exportação de um mundo daqui não trazia nenhuma.
- O texto de `Realm`, `Region` e `Location` fica em `basicInfo`. `description` é campo desconhecido nesses três, em `NPC` e em `Faction`.
- `NPC.personality` é uma lista de textos.
- O traço não diz a categoria: `TraitCategory.traits` lista os traços, e as escolhas iniciais ficam em `maxSelections`.
- `Quest.objectives` é `{id: true}`. O objetivo tem `text` e `status`. A missão não tem `description`, `xp` nem `arc`.
- `Arc` usa `surfacePremise`, `expectedConclusion` e `minQuestsForConclusion`, e não tem nome. `NarrativeEvent` usa `title`.
- `StoryStart` usa `locations` (lista) e `locationAreas`. `location` e `gameMode` são desconhecidos. `GameMode.isDefault` também.
- `ItemDefinition` pede `description`, `category` e `bonuses`. `value` e `damageType` são desconhecidos.
- `Resource` usa `maxValue`, `initialValue`, `rechargeRate`, `restRechargeMultiplier`, `color` e `gainPerLevel`.
- Nível mínimo de habilidade e de traço fica em `requirements: [{type: "characterLevel", amount}]`.
- Gatilhos: as condições lidas têm a forma `{type, operator, value}`. Os efeitos formam uma união fechada de 42 tipos. `quest-fail`, `party-add`, `party-remove`, `faction-reputation` e `event-start` **não existem**: entrar e sair do grupo é `npc-in-party`, e o evento é `narrative-event-start`.
- `MusicCue` e `musicSettings` não existem. A música fica em `gameplayMusicSettings`.
- `Template` muda o que é obrigatório. Missão, arco, evento e traço **sem** `Template` são tratados como registros de uma partida em curso: precisam de dono e de campos como `creationTick` e `status`. Área e objetivo sempre precisam de dono (`Location.areas`, `Quest.objectives`).
- Coordenadas e limites de faixa precisam ser números finitos. As faixas de `successLevelSettings` e de `relationshipStages` precisam de `minScore` e `maxScore`.

**Corrigido na exportação:**

- Tudo o que a exportação **cria** sai completo: registro novo leva os campos obrigatórios e, se for definição, `Template`. Mundo daqui sai com as 23 seções, montadas das regras que o mundo usa (atributos, faixas de resultado, estágios de relação, progressão, perícias, morte, finais, espaços de item, encontros). O que o mundo não tem sai vazio. Nenhum texto de história é inventado.
- Os campos usam os nomes reais listados acima.
- Um dado sem campo real (descrição, XP e arco da missão, valor e tipo de dano do item, modo padrão, modo de um início, nível dos NPCs de uma região, falha de missão e reputação de facção num gatilho) **não vira campo inventado**. Vai no bloco `aidungeonLocal` e volta inteiro quando o arquivo é importado aqui. Sem o bloco, o relatório diz o que ficou de fora.
- Um gatilho com uma condição sem forma no V38 sai **sem efeitos**, com aviso. Com menos condições ele dispararia fora de hora.
- Um documento importado continua sendo alterado só onde o autor mexeu. Se o documento já usa um nome antigo, a edição vai nesse nome e não cria um segundo campo.

**Decisões de mapeamento** (escolhas nossas, não regras do Voyage):

- `start` da categoria de traço ↔ `maxSelections`.
- Região sem célula no mapa ganha a célula livre mais próxima das outras, com 20 km de lado. O local fica em km dentro dela.
- As oito faixas de resultado saem com limites ordinais inteiros (0 a 7), porque aqui a faixa não vem de uma pontuação.
- `combatSettings.tierXPRewards`: os quatro portes do pacote de regras são repartidos nas sete faixas do Voyage.
- O último estágio de relação fecha em 100, e cada estágio termina um ponto antes do seguinte.

**Corrigido na importação:** lê os nomes e formas reais primeiro. Continua lendo, como variante tolerada, o que lia antes: `description` em vez de `basicInfo`, `personality` em texto, `Trait.category`, `startingPicks`, `Quest.objectives` em lista, `Objective.name` e `completed`, `Arc.name`/`premise`/`conclusion`/`minQuests`, `StoryStart.location`, `minLevel`, os nomes antigos de recurso, as condições com `location`/`item`/`quest` e os efeitos `party-add`, `party-remove`, `quest-fail` e `faction-reputation`. Regras iguais ao padrão do motor daqui não são gravadas como regra do mundo.

**Segunda e terceira passadas no validador (14/12).** Com os nomes certos, o validador passou a checar regras entre seções, que as primeiras respostas não mostravam. A exportação corrigida caiu de 175 para 16 erros, depois 3, depois 1:

- `combatSettings` exige `abilityBonus`, `npcDailyHealingAmount`, `damageTypes` e `damageTypePresentation`. Os tipos de dano se declaram ali: a exportação lista os que os tipos de criatura do mundo usam.
- `relationshipStages` precisa cobrir de -100 a 100. O vínculo do motor vai de 0 a 100, então a exportação converte (`2·v − 100`) e a importação desfaz a conta quando o campo é `minScore`.
- Em `successLevelSettings.tiers`, só a faixa mais baixa fica sem `minScore` e só a mais alta sem `maxScore` (`null`).
- `itemSettings.tiers` é obrigatório: de 1 a 10 faixas, id sem acento (`epico`, `lendario`), `description` e `rarityGuidance` com texto. Saem as cinco raridades do motor; as faixas de valor são escolha nossa.
- `progressionSettings.abilityPointsPerGrant` precisa ser inteiro positivo.
- O atributo de um personagem pronto não pode passar de `maxStartingAttribute`: o limite sobe até caber o maior.
- A categoria de cada espaço de equipamento precisa estar em `itemCategories` e ser a do item que o ocupa.
- `Location.x`/`y` ficam a no máximo meio `regionSize` do centro da região. Região maior que isso sai em escala (o desenho se mantém; a posição exata viaja no bloco de extensão).
- `Trait.attributes` e `Trait.abilities` são obrigatórios (lista vazia serve).

**Resultado no validador real.** A amostra dos testes (`tests/voyage_samples.rich_world`) passa nos estágios `draft` e `publish` com **0 erros e 0 avisos**. Os três mundos iniciais, com e sem o bloco, saem com **1 erro**, o mesmo nos três: `gameplay-music.empty-catalog`. O Voyage exige ao menos uma família de música, com uma variante que tenha endereço HTTPS. Um mundo feito aqui não tem faixa hospedada em endereço público, e a exportação não inventa uma: o relatório avisa o autor, e a faixa tem de ser enviada no Studio. Os avisos que sobram são NPC sem `type` (aqui o tipo é opcional), a perícia citada por traço (o validador responde "No allowed IDs exist yet" e não diz onde perícias se declaram) e o bloco `aidungeonLocal`.

**Resultado local** (`tools/export_v38_samples.py`, sem rede): o conferidor aplica as mesmas regras e dá o mesmo resultado: zero erros além do da música (marcado como "sem música" no resumo) e zero campos desconhecidos.

**O validador não disse** (marcado no código em `voyage_schema.NOT_STATED`, e avisado pelo conferidor como "não confirmado"):

- os campos opcionais de `combatSettings` depois de `defaultTierId` (a mensagem veio cortada);
- onde se declaram as perícias que um traço cita;
- os campos opcionais de `successLevelSettings.tiers[]` e a forma completa de `itemSettings.tiers` e de `gameplayMusicSettings` (mensagens cortadas);
- os efeitos `player-resource`, `player-skill`, `player-attribute` e `player-traits` (nome cortado na mensagem) e todas as condições além de `party-location`, `quest-status`, `player-item`, `time-of-day`, `action`, `game-tick` e `player-resource`;
- os campos opcionais que nenhum documento nosso enviou. Uma mensagem de erro só lista o obrigatório que falta. Por isso não sabemos onde ficam a descrição, o XP e o arco de uma missão, o valor e o dano de um item, o modo padrão, o modo e os itens de um início;
- `NPC.basicInfo` (está no OpenAPI, no pedido de imagem), `Faction.basicInfo` e as chaves no plural de `imagePromptConfiguration`: a exportação escreve os três, e nenhum foi confirmado;
- a escala dos números das seções de regra: só o tipo é dito;
- se `storySettings`, `narratorStyle`, `entities` e os marcadores de versão são obrigatórios (os três documentos os tinham).

**Risco conhecido.** A exportação compara o cenário guardado com uma importação refeita do documento original. Um mundo importado de um arquivo de forma real **antes** desta correção foi lido pelo leitor antigo, que não lia `basicInfo` de locais, NPCs, regiões e reinos, a personalidade em lista, os arcos (sem nome) nem os objetivos em `{id: true}`. Reexportar essa cópia antiga grava esses vazios sobre o documento. O documento guardado está intacto; o remédio é importar o arquivo de novo. Não há trava para isso: ela pede guardar, junto da importação, a revisão do leitor.

## 10. Como reproduzir as fontes

```bash
curl -s https://api.unofficial.voyage/sections.json | python3 -c 'import json,sys;d=json.load(sys.stdin);print(len(d));[print(x["tab"],x["section"]) for x in d]'
curl -s https://api.unofficial.voyage/schema.json | head -c 200        # "heroesVersion":{"_type":"literal","value":38}
curl -s https://api.aidungeon.com/creator/v1/openapi.json | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["info"]["title"],d["info"]["version"]);[print(m.upper(),p) for p,o in d["paths"].items() for m in o if m in ("get","post","put","patch","delete")]'
curl -s https://api.aidungeon.com/creator/v1/agent-guide.md | less
```

## 11. Referências oficiais por decisão

| Tema | Evidência de produto ou contrato | Matriz |
|---|---|---|
| Criar e editar | Mundos e mods podem ser criados por formulários e têm representação de dados editável. [Primeiro mundo](https://help.voyage.io/voyage/making-your-first-world-in-studio) · [Guia do Studio](https://voyage.io/studio/api-docs/getting-started) | A1–A3 |
| Assistente | Há autoria em linguagem natural e ações durante a partida com confirmação. O uso da chave de criador é documentado separadamente das operações privadas de chat do Studio. [Assistente](https://help.voyage.io/voyage/asking-the-studio-assistant-to-build-and-change-things) · [Edição na partida](https://voyage.io/whats-new/feature/announcement%3Avoyage-in-game-studio) | A4, A5, A15 |
| Agente próprio | Ferramentas do autor podem usar um contrato publicado. A API documenta autenticação, limites e revisão condicional de mudanças. [Guia do agente](https://api.aidungeon.com/creator/v1/agent-guide.md) · [Contrato](https://api.aidungeon.com/creator/v1/openapi.json) | A4, A13, A17 |
| Versões | O rascunho de criação tem revisões e o autor pode atualizar a publicação. A aplicação automática de uma versão nova a um save antigo continua sem confirmação. [Publicação](https://help.voyage.io/voyage/testing-publishing-and-updating-your-world) · [Revisões](https://voyage.io/studio/api-docs/revisions) | A6, A7, A14 |
| Mods e remixes | Um remix cria uma cópia editável. Um mod aplica mudanças sobre um mundo. A prévia de adições, alterações e remoções é documentada no arquivo principal. [Guia](https://help.voyage.io/voyage/using-mods-and-remixing-worlds) · [Notas de novembro](https://voyage.io/whats-new/patch/announcement%3A16fdf042-8538-4146-a5e9-77a2eadb0adb) | A8, A9 |
| Publicação e descoberta | Classificação e regras de publicação cobrem também o material exibido na vitrine. A API admite metadados de capa, descrição, trailer e tags. O arquivo do produto distingue curtidas, visitas, marcadores e remixes. [Diretrizes](https://help.voyage.io/faq/voyage-community-guidelines) · [Publicação](https://voyage.io/studio/api-docs/publishing) · [Descoberta](https://voyage.io/whats-new/patch/patch%3A100001203) | A9–A11 |
| Coautoria | A Creator API delimita as operações ao proprietário. Isso esclarece a permissão da chave, mas não prova que nenhuma interface ou programa da Latitude ofereça coautoria. [Referência](https://voyage.io/studio/api-docs/reference) | A12 |
| Testes de jogo | Há teste automatizado do rascunho e feedback sobre a experiência. O canal beta descreve também o uso de save solo como ponto de partida. [Arquivo principal](https://voyage.io/whats-new/patch/announcement%3Ad995e11b-7fb6-4ec9-813a-47341e2e5e53) · [Beta](https://www.reddit.com/r/Voyage/comments/1yh5qt0/beta_december_9th_2026_patch_notes/) | A16 |
| Autonomia e acesso | A gravação no Studio hospedado exige rede. A plataforma oferece formas de acesso gratuito e recursos sujeitos a limites ou planos. Nosso alvo é manter a criação e a inferência no equipamento do operador. [Configuração da ferramenta](https://voyage.io/studio/api-docs/getting-started) · [Acesso](https://help.voyage.io/voyage-access) · [Provas locais](geracao-local.md) | A13, A17, A18 |
