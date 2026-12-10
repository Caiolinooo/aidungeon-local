# Geração local: o que o jogo consegue fazer sem serviço externo

**Atualização após a pesquisa, em 10/12.** A produção passou a usar texto, embeddings, imagem e voz na VM. O ensaio com a internet bloqueada completou uma aventura ilustrada e narrada. As observações abaixo registram o estado anterior à mudança. [Migração e resultados](../vm_runbooks/2026-12-10-autonomia.md)

Pesquisa de 10 de dezembro de 2026, sobre o checkout `582a66b`, com leituras na VM `vm.groupabz.com` entre 16h15 e 16h22 (horário de Brasília). A pergunta é quanto da experiência estilo Voyage (texto, imagem, visual novel, narração falada, música e memória) roda só com o hardware do operador, sem Latitude, sem provedor pago e sem a chave Voyage.

**Resposta curta.** Quatro funções provaram, nesta pesquisa ou em ensaio registrado, que rodam inteiramente na VM: texto de aventura, imagem, voz e memória. A visual novel monta suas telas com esses mesmos produtos e não gera nada próprio. Música não existe no jogo, nem local nem remota.

O **staging** já é um jogo autônomo: narrador, embeddings, ComfyUI e voz apontam para `127.0.0.1` ou para a própria VM. A **produção** não é autônoma hoje. Narrador, papéis auxiliares do LLM e embeddings vão para a Nous (`inference-api.nousresearch.com`). Imagem e voz rodam localmente, mas o texto em inglês das imagens também é escrito por esse LLM externo.

## Prova nova desta pesquisa

| Função | O que foi feito | Resultado | Amostra |
|---|---|---|---|
| Texto de aventura (pt-BR) | Uma chamada ao `llama-server` local na porta 1234. Os 5 slots estavam ociosos e a produção não usa essa porta. | 345 tokens em 9,47 s: 42,0 tok/s de geração e 135 tok/s de prompt, `finish_reason=stop` | [narracao-farol-qwen4.md](amostras/narracao-farol-qwen4.md) |
| Fala curta (pt-BR) | Uma fala pela rota do jogo `POST /api/tts/stream` do staging, com OmniVoice residente, voz M1 e emoção `fear` | Primeiro áudio em 1,58 s, 5,83 s de fala prontos em 2,93 s. O Whisper local recuperou o texto (só grafou "Yara" por "Iara"). | [fala-tome-omnivoice-m1.wav](amostras/fala-tome-omnivoice-m1.wav) |
| Ditado (STT) | O mesmo WAV enviado a `POST /api/stt` do staging | Transcrição correta com Whisper large-v3-turbo em CUDA, confirmado no log de boot do serviço | Mesmo arquivo |
| Memória (embeddings) | Três frases enviadas a `llama-embeddings` na porta 8091, só CPU | Vetor de 1024 dimensões em 0,96 s. As duas frases sobre a chave do farol tiveram cosseno 0,639, contra 0,427 da frase sem relação. | Não houve; só números |

Detalhes, hashes e limites de cada amostra estão em [amostras/README.md](amostras/README.md). O texto tem falhas: terceira pessoa em vez de segunda e uma palavra inexistente. Uma amostra prova o caminho, não a qualidade média.

## Imagem

**Nenhuma imagem nova foi gerada.** O ComfyUI da porta 8188 é o mesmo que pinta para a produção. Com o Colab desligado, a regra de `_live_url` em [settings_store.py](../../backend/app/settings_store.py) devolve o trabalho para a máquina local, e havia um jogador ativo na produção às 16h14. Enfileirar um prompt ali mexeria na fila de produção, o que esta pesquisa não podia fazer.

**Ensaio anterior, sem publicar a imagem.** O histórico do ComfyUI mostra 12 execuções concluídas hoje, entre 14h39 e 15h50, cada uma com **15,8 a 22,8 s de execução**. São imagens de jogos reais e ficaram privadas. O último grafo lido tem estes nós:

- pesos `flux-2-klein-4b-fp8.safetensors` (UNET), CLIP `qwen_3_4b` e VAE `flux2-vae`;
- `Flux2Scheduler` com 4 passos e CFG 1, em 1344×768;
- dois pares `ReferenceLatent` com as imagens de referência reduzidas a 0,25 MP, que mantêm o rosto e a roupa estáveis entre cenas.

A tabela `jobs`, lida só em modo leitura, dá a visão de sete dias. A coluna "Fila" mede da criação do job ao início. "Execução" inclui o LLM escrevendo o prompt de imagem.

| Banco | Tipo | n | Fila (mediana) | Execução (mediana / p90) |
|---|---|---:|---:|---:|
| Produção (prompt escrito pela Nous) | `scene_backdrop` | 30 | 1,6 s | 19,8 / 27,3 s |
| Produção | `character_portrait` | 35 | 47,9 s | 18,9 / 24,7 s |
| Staging (tudo local) | `scene_backdrop` | 5 | 0 s | 44,9 / 45,9 s |
| Staging | `character_portrait` | 5 | 116,1 s | 45,6 / 46,6 s |

O staging, todo local, leva mais que o dobro da produção. A pintura em si é igual nos dois. O prompt em inglês no staging sai do narrador local e disputa os mesmos slots dos turnos. Os registros não isolam o efeito dessa disputa dos demais fatores. Os jobs do staging também rodaram ontem, quando a VM ainda tinha o balloon de 12 GB e trocava memória com o disco. Já houve prova de imagem 100% local, portanto, mas o número de latência do staging está inflado e precisa ser medido de novo.

As falhas de imagem dos últimos sete dias se dividem em quatro grupos:

- **3/12, provedor remoto mal configurado:** 18 `HTTP 404 em images/generations` e 14 `this image provider has no img2img`. O provedor OpenAI-compatível remoto não tinha a rota esperada nem img2img. O provedor salvo hoje é `comfyui`.
- **9 e 10/12, sobrecarga:** 4 casos de timeout de 300 s ou prazo do job vencido, na época do balloon.
- **Staging:** 7 casos de "Image generation is disabled", um desligamento proposital para os testes de turno.
- **Staging, circuito do LLM:** 2 casos de circuit breaker aberto.

Para renovar a medição, executar um único prompt original de quatro passos em fila isolada ou em uma janela ociosa. Registrar espera, preparo do prompt e tempo de GPU separadamente.

Vídeo também é local. O LTXV 2B fez 121 quadros em 35,25 s, conforme o [benchmark do deploy](../../deploy/vm/README.md#vídeo-real-ltxv-2b-distilled). O único `turnaround_clip` da semana em produção levou 1.741 s, provavelmente com o Wan, que é o motor da produção (`runtime.models.video=wan`).

## Funções equivalentes às da Voyage

| Função | Como o jogo faz | Roda local? | Dependência externa hoje |
|---|---|---|---|
| Narração de texto | Papéis `narrative` e `choices` no `llama-server` (Qwen4-35B-A3B IQ4_XS). Há ainda os papéis `chronicle`, `turn_gate`, `sim_intent`, `turn_check`, `summary` e `vision`. | **Sim**, provado hoje e em uso no staging | Na produção, os 4 grupos de papéis vão para a Nous (`~openai/gpt-luna-latest`) |
| Simulação (relógio, clima, fome, morte, NPCs) | Código Python determinístico em `backend/app/sim/`. A IA só entra em pontos isolados. | **Sim**, sem GPU | Nenhuma |
| Imagens (cena, retrato, See) | ComfyUI + FLUX.2 Klein 4B fp8, 4 passos, com referência | **Sim**, ensaio anterior | O prompt em inglês vem do LLM, que na produção é a Nous |
| Visual novel | [VisualNovel.jsx](../../frontend/src/pages/VisualNovel.jsx) repete os beats salvos, fundos `scene_backdrop` e retratos prontos, e continua pela mesma rota `POST /action` | **Sim**, porque só consome o que já foi gerado | Herda a do narrador |
| Narração falada | OmniVoice Q8 residente (`omnivoice-serve`, cerca de 1,4 GB de VRAM) no servidor ABZ (porta 8001), com fila justa por trecho e clones `cv_*` do jogo | **Sim**, provado hoje | Nenhuma (`/voice/v1` é a própria VM atrás do nginx) |
| Ditado | Whisper large-v3-turbo int8 em CUDA no mesmo servidor | **Sim**, provado hoje | Nenhuma |
| Memória longa | Resumo rolante (papel `summary`) mais banco de memórias com busca semântica (`top_k` 12) em [context_builder.py](../../backend/app/context_builder.py) | **Sim**: embeddings Qwen3-0.6B em CPU (0 MiB de VRAM), provados hoje | Na produção, embeddings `openai/text-embedding-3-large` via Nous, e o resumo também é feito por lá |
| Música e trilha | Não existe. O único "música" do código é a descrição de uma perícia em [utils.js](../../frontend/src/utils.js). | Não há função | Não há |

Música seria trabalho novo. A L4 da VM não tem folga para mais um modelo residente (veja os gargalos). Um gerador de trilha, se vier, deveria pré-gerar poucas faixas por clima ou lugar fora do turno, ou rodar no Colab, nunca a cada turno.

## Custos

**Local (VM).** A VM é um custo fixo do operador. Nenhuma chamada local tem tarifa, e não medi energia. O preço real está na memória. Ocupação às 16h20:

| Recurso | Uso |
|---|---|
| VRAM da L4 (23.034 MiB) | Narrador 10.546 MiB, ComfyUI 5.542 MiB (pesos carregados), processo Python do servidor de voz 1.822 MiB (inclui o Whisper), OmniVoice 1.364 MiB. Livres: cerca de 3,2 GiB, segundo o ComfyUI. |
| RAM (36 GB, balloon já removido) | 33,5 GB usados, dos quais 17,3 GB são memória compartilhada fixa do `-cmoe` do narrador. Restam 2,4 GB disponíveis e há 4,6 GB de swap em uso. |
| Disco | 91% ocupado, 35 GB livres em `/`, o que limita novos modelos |

**Integração Colab existente no projeto.** O código pode encaminhar pedidos a uma GPU que disponibilize ComfyUI, LLM ou voz por túnel e registrar o endereço com `POST /api/runtime/register`. A aventura, o banco e as imagens finais ficam na VM, e quando o Colab some a máquina local assume. Não aloquei Colab e não consultei preços nesta pesquisa. Medições registradas antes:

- Z-Image 1024² levou 84 s numa T4, contra 28 s na L4 da VM. A T4 não acelera o jogo.
- A criação de runtime costuma responder `NO_RUNTIMES` por um ou dois minutos.
- A Cloudflare às vezes recusa túneis rápidos.

Para testes gratuitos, o Colab permite uso interativo no notebook, com GPU sujeita à disponibilidade. A FAQ restringe serviços de hospedagem alheios à computação interativa e, no nível gratuito, usar primariamente outra interface web no lugar do notebook. Um servidor de geração permanente para o jogo precisa da VM ou de computador próprio. [FAQ oficial do Colab](https://research.google.com/colaboratory/faq.html)

O estado de hoje é `colab/status = off`. A produção, mesmo assim, guarda `runtime.mode = colab` com URLs `trycloudflare` antigas, e só funciona porque o fallback local entra em ação. Isso é uma armadilha de configuração, não um defeito de geração.

**Externo pago (fora do escopo autônomo).** É a Nous na produção, para texto e embeddings. Não medi custo e não chamei.

## Gargalos

1. **Um narrador para tudo.** No modo local, todos os papéis do LLM disputam os 5 slots da porta 1234: turno, escolhas, juiz de NPC, crônica, resumo e prompt de imagem. Essa disputa é uma explicação plausível para a diferença observada. As condições de RAM dos ensaios também diferiram. Hermes e Open WebUI também usam essa porta.
2. **Pouca RAM.** O `-cmoe` fixa cerca de 17 GB. Com o balloon, a VM chegou a trocar memória com o disco, o watchdog reiniciou o narrador em loop e o `cudaMalloc` falhou porque o ComfyUI segurava VRAM.
3. **VRAM disputada.** Imagem, voz e narrador cabem juntos só com o FLUX.2 Klein 4B. O Wan 2.2 e o Z-Image maior não cabem ao lado do narrador. Um restart do narrador com o ComfyUI carregado pode falhar.
4. **Fila de imagem.** No retrato, a espera é maior que a pintura (fila mediana de 48 s na produção e 116 s no staging).
5. **Qualidade do texto local.** Escreve bom português, mas obedece pouco às instruções de forma (pessoa gramatical) e solta neologismos de vez em quando. Os juízes do jogo (`turn_check` e outros) precisam continuar ativos.
6. **Licenças**, que importam se o jogo for distribuído:
   - OmniVoice GGUF é CC BY-NC 4.0.
   - A referência da voz M1 não tem origem registrada.
   - A ficha do FLUX.2 Klein 4B FP8 e a licença do modelo fonte do Qwen4 Uncensored indicam Apache 2.0. Os pesos de voz usados indicam CC BY-NC 4.0. Registrar a origem dos componentes e das referências ao preparar um pacote redistribuível. [FLUX.2 FP8](https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8) · [Texto de origem](https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored/blob/main/LICENSE) · [Quantização do narrador](https://huggingface.co/bartowski/OpenUncensored_Qwen4-35B-A3B-Uncensored-GGUF) · [OmniVoice](https://huggingface.co/Serveurperso/OmniVoice-GGUF)

## Jogo autônomo × geração em nuvem opcional

| Camada | Autônomo (só VM) | Nuvem opcional |
|---|---|---|
| Regras, simulação, saves, VN | Sempre local | — |
| Narrador e papéis do LLM | `llama-server` 1234 (perfil do staging) | Nous ou outro perfil por grupo de papéis. O Colab pode hospedar o LLM. |
| Memória | Embeddings 8091 em CPU mais resumo local | Embeddings remotos |
| Imagem e vídeo | ComfyUI 8188 (FLUX.2 Klein, LTXV) | ComfyUI no Colab por túnel, com fallback local automático |
| Voz e ditado | Servidor ABZ 8001 (OmniVoice e Whisper) | Instalador de voz no Colab (OmniVoice e Whisper), ainda não provado numa sessão real |
| Música | Não existe | Não existe |

Os provedores de produção podem ser apontados à VM por configuração. Para comprovar autonomia operacional, ainda é necessário reindexar, testar os caminhos auxiliares e observar o comportamento quando cada provedor falha.

- apontar os 4 grupos de papéis e os embeddings para os endpoints locais, como o staging já faz;
- trocar `runtime.mode` para `local`.

Antes disso, convém aceitar dois custos e cuidar de uma migração:

- turnos mais lentos;
- as medianas históricas de imagem local foram superiores às da produção, em condições de RAM diferentes;
- embeddings de outra dimensão: 1024 locais contra os 3072 do `text-embedding-3-large`, salvo configuração reduzida. Memórias salvas com um modelo não servem para busca com o outro, então é preciso recalcular os vetores das aventuras antigas ou aceitar a perda de recall nelas. Há uma operação mais específica para preservar o texto original. `POST /api/adventures/{id}/consistency/repair` com `{"check":"memories"}` recalcula vetores ausentes ou rotulados com outro modelo e salva suas dimensões. O teste de reindexação de uma memória sem vetor passou com rede externa isolada. A migração das campanhas reais não foi executada. [Reindexação](../../backend/app/consistency.py#L487) · [Teste](../../tests/test_consistency.py#L134)

## Método e limites

- **Leituras na VM:** `nvidia-smi`, `free`, `/slots`, `/queue`, `/history` e `/system_stats` do ComfyUI, `GET /api/settings/*` de produção e staging com segredos mascarados na saída, e o SQLite aberto com `mode=ro`.
- **Inferência:** ensaios de texto, síntese, transcrição e vetorização:
  - uma de texto na porta 1234;
  - uma de TTS e uma de STT no staging (porta 2123);
  - uma de embeddings na porta 8091.
- **O que não foi feito:** nenhum serviço reiniciado, nenhuma configuração ou fila alterada, nenhuma chamada à Nous, à Voyage ou à Latitude, nenhum Colab, commit ou push. A chave do narrador foi lida do processo dentro da VM e não saiu de lá.
- **Alcance das amostras:** uma de cada. Não houve comparação de qualidade com a Voyage nem teste de vários jogadores ao mesmo tempo.
- **Fontes anteriores:** [deploy/vm/README.md](../../deploy/vm/README.md), [config/settings.json](../../config/settings.json), [pesquisa de voz de 9/12](../pesquisas/2026-12-09-voz-e-video/testes-pt/ponte-reproducao.md) e [testes de voz em pt](../pesquisas/2026-12-09-voz-e-video/testes-pt/README.md).
