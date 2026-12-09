# Deploy na VM (vm.groupabz.com)

O backend é FastAPI + SQLite **persistente** e serve também o build do frontend
(SPA). Este documento descreve a instalação que roda hoje na VM.

## Como está hoje

| Item | Valor |
|---|---|
| Diretório do app | `/home/caio/aidungeon` (código copiado do checkout `/home/caio/aidungeon-git` pelo `tools/deploy.sh`) |
| Serviço | `aidungeon.service` (usuário `caio`), uvicorn na porta **2122** |
| Python | venv em `/home/caio/aidungeon/backend/venv` |
| Segredos | `/home/caio/aidungeon/.env` (lido via `AIDUNGEON_ENV_PATH`) |
| Banco | `/home/caio/aidungeon/data/aidungeon.db` |
| Imagens | `/home/caio/aidungeon/data/images/` |
| Frontend | `/home/caio/aidungeon/frontend/dist` (servido pelo FastAPI) |
| HTTPS | nginx `aidungeon-https.conf`: `https://vm.groupabz.com:8443` → `127.0.0.1:2122` (Let's Encrypt); access log sem query string, porque o EventSource do SSE leva o token em `?token=` |
| LLM | `llama-server.service` na porta 1234, 5 slots (seção abaixo) |
| Watchdog | `slot-watchdog.timer` (a cada 10 s) reinicia o llama-server com slot preso |
| Embeddings | `llama-embeddings.service` (`--n-gpu-layers 0 --device none`, `CUDA_VISIBLE_DEVICES=`; 0 MiB de VRAM) na porta 8091 |
| Imagem | ComfyUI/FLUX.2 Klein 4B distilled em `127.0.0.1:8188`; Z-Image Q4_K_M é o perfil compacto, H3 UD-Q2 o vídeo alternativo. FineView continua disponível para rollback. O Forge/epiCRealism está desligado desde 27 nov 2026 (ver "Imagem: Forge Neo") |
| Voz | `abz-voice-audio.service` em `https://vm.groupabz.com/voice/v1`. O jogo pede `omnivoice` (OmniVoice Q8 na GPU). Supertonic permanece para `tts-1` e `supertonic-3`. Drama-3 não cabe nesta L4: `drama3.md` |
| Staging | `aidungeon-staging.service`, `127.0.0.1:2123`, código em `/home/caio/aidungeon-staging` |
| Backups | `/home/caio/aidungeon-backups/` (banco e código de antes de cada deploy) |

Unit atual do app (`/etc/systemd/system/aidungeon.service`):

```ini
[Unit]
Description=AIDungeon Local (FastAPI + SPA)
After=network.target

[Service]
Type=simple
User=caio
WorkingDirectory=/home/caio/aidungeon/backend
Environment=AIDUNGEON_ENV_PATH=/home/caio/aidungeon/.env
ExecStart=/home/caio/aidungeon/backend/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 2122
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```
## Desempenho

- O app usa contexto de 32768 tokens, escala dinâmica 1.0 e DRY nos últimos 512 tokens. O NPC gate é ignorado quando não existe NPC vivo e, quando necessário, tem teto de 400 tokens de saída.
- **Benchmark LLM de 1 nov 2026:** 128 tokens com thinking desabilitado; TTFT 1,89 s, geração 6,49 s, total 8,38 s e 19,73 tok/s. A credencial foi validada sem ser persistida nem impressa.
- **11 nov 2026:** llama.cpp upstream com `--moe-cache-mib 2048`: 65,9 tok/s de geração na mesma VRAM (seção llama-server).
- O prompt textual de retratos é preparado antes de entrar na fila do worker de GPU. O polling do ComfyUI usa 0,25 s; o piso de configuração é 0,2 s.
- O cliente de voz mantém conexões HTTP por endpoint e faz upload do RVQ de uma voz clonada uma vez por processo, validando o hash local antes do PUT.
- Em `/home/caio/Desktop/abz-voice-local/audio_server.py`, o streaming OmniVoice precisa usar `proc.stdout.read1(65536)`. `read(65536)` segura PCM até encher o buffer ou encerrar o processo. No benchmark M1 com 169 caracteres, `read1` antecipou o primeiro PCM de 10,709 s para 8,814 s e o WAV completo de 10,974 s para 9,059 s, sem mudar modelo, texto ou bytes PCM.
- **1 nov 2026.** Um `omnivoice-tts -o -` abandonado ficou bloqueado em `anon_pipe_write`; o pai manteve `_omni_lock` e todas as sínteses seguintes estouraram `ReadTimeout`, embora `/health` e o serviço continuassem ativos. Encerrar o filho não bastou; `systemctl restart abz-voice-audio` liberou o lock e o TTS voltou em 7,822 s. O cache LRU novo, testado com o mesmo texto/voz/emoção, respondeu a primeira síntese em 5,033 s e a repetição idêntica em 0,0114 s. Health simples não detecta esse deadlock; em timeout, inspecionar filhos `omnivoice-tts` e o lock antes de reiniciar.


Esta versão também aplica as migrations `035_story_starts.sql` (inícios),
`036_dm_mode.sql` (fila do DM), `037_publications.sql` (catálogo/remix) e
`038_mods.sql` (mods versionados). O smoke deve terminar em `user_version=38`
e `integrity=ok`. A cópia jogável de uma publicação não contém actions,
jogadores ou memórias da origem. Não usar `--with-db` no deploy normal: as
migrations preservam os saves e o backup automático já é feito antes do boot.

## Atualizar o código (G9)

Sempre passa pelo staging antes (seção abaixo).

O código chega por git. O repositório é privado e a VM não tem credencial do
GitHub, então o checkout `/home/caio/aidungeon-git` tem como `origin` um
repositório bare na própria VM (`/home/caio/aidungeon.git`), que recebe
`git push` por SSH de quem faz o deploy. Com uma deploy key do GitHub na VM,
basta `git -C /home/caio/aidungeon-git remote set-url origin
git@github.com:Caiolinooo/aidungeon-local.git`.

Os diretórios dos apps continuam onde estão: `.env`, `data/` e o venv ficam
neles, porque staging, watchdog e ferramentas usam esses caminhos fixos. O
`tools/deploy.sh` copia só o código do checkout (`backend/app`, `memory`,
`migrations`, `schema.sql`, `requirements.txt`, `exporter.py`, `importer.py`
e `config/`).

```bash
# instalação (uma vez)
ssh caio@vm.groupabz.com git init --bare /home/caio/aidungeon.git
git push ssh://caio@vm.groupabz.com/home/caio/aidungeon.git <branch>     # na máquina local
ssh caio@vm.groupabz.com git clone /home/caio/aidungeon.git /home/caio/aidungeon-git

# cada deploy
git push ssh://caio@vm.groupabz.com/home/caio/aidungeon.git <branch>     # na máquina local
cd /home/caio/aidungeon-git                                               # na VM
tools/deploy.sh --target staging --ref origin/<branch>
tools/deploy.sh --target main --ref <commit testado no staging>
```

O `deploy.sh`:

1. com `--ref`, faz `fetch` e `checkout --detach` e reexecuta a versão nova
   de si mesmo (recusa checkout com mudança local);
2. não espera o jogador parar: a trava de 10 min sem uso foi removida em
   12/11/2026 (`--idle-min` e `--force` ainda são aceitos, sem efeito);
   sem a senha do sudo, `DEPLOY_RESTART="tools/restart_service.sh <unit> <porta>"`
   reinicia o serviço (SIGTERM, 15 s de espera e SIGKILL se o uvicorn ficar
   preso esperando o stream de eventos do navegador fechar);
3. faz backup do banco (API de backup do sqlite) e do código, com o `DEPLOYED`
   anterior, em `/home/caio/aidungeon-backups/deploy-<alvo>-<data>/`;
4. copia o código, roda `pip install` se o `requirements.txt` mudou (o venv é o
   do app principal, o staging usa o mesmo) e, só com `--frontend`, faz
   `npm ci && npm run build` no checkout e copia o `dist`. Sem a flag o
   `frontend/dist` do alvo fica como está;
5. grava `DEPLOYED` (commit, data, backup) no diretório do app, reinicia o
   serviço (as migrations rodam no boot, em `db.init_db`) e roda
   `tools/smoke_check.py`: 401 sem token, `GET /api/adventures` 200,
   `GET /api/health/llm` 200 e as migrations registradas no banco. LLM fora do
   ar só gera aviso;
6. smoke falhou: volta o código do backup, reinicia e sai com 1.

Rollback manual:

```bash
tools/deploy.sh --target main --rollback /home/caio/aidungeon-backups/deploy-main-<data>
tools/deploy.sh --target main --rollback /home/caio/aidungeon-backups/deploy-main-<data> --with-db
```

O rollback também salva o estado atual antes. As migrations só acrescentam
(colunas, tabelas e índices) e o código anterior roda no banco novo, então o
`--with-db` só é preciso se uma migration estragou dados; ele perde o que foi
gravado depois do backup. Deploy, rollback e o rollback automático foram
testados com um uvicorn local (`tools/README.md`, seção 2.4).

## Staging

Mesmo venv e mesmo `.env` do app, código e banco próprios, só em `127.0.0.1`.
Usa o mesmo llama-server e o mesmo Forge do app principal: teste fora do horário
de jogo. Unit em [`aidungeon-staging.service`](aidungeon-staging.service).

```bash
# na VM: renova o banco do staging com uma cópia do app principal (opcional)
S=/home/caio/aidungeon-staging; mkdir -p $S/data
python3 -c "import sqlite3,sys; s=sqlite3.connect('/home/caio/aidungeon/data/aidungeon.db'); d=sqlite3.connect(sys.argv[1]); s.backup(d)" $S/data/aidungeon.db
rsync -a /home/caio/aidungeon/data/images/ $S/data/images/
rsync -a /home/caio/aidungeon/frontend/dist/ $S/frontend/dist/
# e sobe o código novo
cd /home/caio/aidungeon-git && tools/deploy.sh --target staging --ref origin/<branch>
```

Aceite com `tools/replay_turn.py` (ver `tools/README.md`), rodando na própria VM:

```bash
python3 tools/replay_turn.py --env-file /home/caio/aidungeon/.env \
    --adventure dd5a6fa4c0394dd3832a1261778ef5a2 \
    --turn "do:saiam todos, quero apenas a clara aqui" --turn "say:clara? tudo bem?" \
    --see-during-turn
```

No app principal (2122), só chamadas que não gravam (estado, `/choices`,
`/api/health/llm`): o replay escreve turnos na história.

## Imagem: Forge Neo

> **27 nov 2026:** `sd-webui-forge.service` foi parado e desabilitado
> (`systemctl disable --now`). Ele não era o provider ativo e segurava 5,9 GB
> de RAM e 392 MiB de VRAM, que passaram para o narrador em 4 bits (seção
> llama-server). Para abrir disco saíram o `venv` (6,3 GB) e os adaptadores de
> `models/ControlNet` e `models/ControlNetPreprocessor` (9,7 GB); código,
> `config.json`, `ui-config.json` e `webui-user.sh` seguem em
> `/home/caio/sd-webui-forge-neo`, com a lista do que saiu em
> `REMOVIDO-20261127-*.txt`. Os checkpoints SDXL ficam na pasta do A1111, que
> não foi tocada. Para voltar: recriar o venv, baixar os adaptadores da lista e
> `sudo systemctl enable --now sd-webui-forge.service`. Enquanto isso, o
> provider `sdwebui` não responde.

Desde 19 out 2026 o app principal e o staging falam com o Forge Neo
(`Haoming02/sd-webui-forge-classic`, branch `neo`) em
`http://127.0.0.1:7861`. Código em `/home/caio/sd-webui-forge-neo`. Unit
[`sd-webui-forge.service`](sd-webui-forge.service). Checkpoint
`epicrealismXL_vxviiCrystalclear.safetensors` e VAE `sdxl-vae-fp16-fix.safetensors`,
apontados para a pasta do A1111 (`--forge-ref-a1111-home /home/caio/sd-webui`).
O corpo segue DPM++ 2M, scheduler Karras, CFG 5, 20 passos. No
`config.json` do Neo, `res_step` é 8: o retrato no ar é 800×720, e o
padrão 64 recusaria esses dois lados.

O Neo tirou o `--medvram`. No lugar: `--cuda-malloc --expandable-segments
--cuda-stream --tiled-conv2d 128` e `setting_allocated_vram` 1.0. Com 0,25 o
Neo reservava ~17 GB e via 0 MB úteis (o modelo inteiro ia para a RAM). Com
1.0 ele ocupa o buraco livre: pico medido ~4,5 GB no 512 e o 800×720 em 20
passos voltou HTTP 200 em 24 s, com o `llama-server` ainda em ~14,5 GB e
`GET /health` 200.

## Z-Image Turbo e H3 compacto

O FLUX.2 Klein 4B distilled é o perfil de imagem ativo: 848×816 em 4 passos
levou 24,8 s na L4 com o narrador carregado. O Z-Image Q4_K_M (UNet 3,85 GB,
encoder Qwen3 4B FP8 na CPU e VAE ae) fica instalado como rollback/experimento:
mediu 44,5 s em bancada isolada e 51,7–61,8 s nos jobs reais, por isso não é o
default. Instalação do Z-Image:

```bash
bash deploy/vm/install_z_image_turbo.sh
```

O vídeo H3 usa `minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf` (8,06 GB), VAE INT8
(2,81 GB) e o encoder Qwen3-VL 4B INT8 já instalado (4,83 GB) com a matriz
`mmh3-4b-ClipProj-v3.1-mlp` (0,50 GB). O encoder roda em CPU e a projeção
entrega os 5120 canais esperados pelo H3. Medições reais, 768×448, 8 passos:

| Modelo | Frames | Tempo |
|---|---:|---:|
| LTXV 2B distilled | 121 | ~35,3 s |
| H3 UD-Q2 + 4B projetado | 56 | 135,4 s |
| H3 UD-Q2 + 4B projetado | 121 | 259,7 s |
| Wan 2.2 Q8 anterior | 121 | ~577,6 s |

```bash
bash deploy/vm/install_h3_small.sh
```

O instalador move `custom_nodes/ComfyUI-GGUF` para
`custom_nodes-disabled/ComfyUI-GGUF` e ativa o fork CCTech, que lê GGUF H3
pruned. A troca é reversível e o Z-Image continua no mesmo loader. O Wan 2.1
e o FineView permanecem como rollback, não como defaults.

Rollback: parar o Forge, subir o A1111 e devolver a URL.

```bash
sudo systemctl disable --now sd-webui-forge.service
sudo systemctl enable --now sd-webui.service
# image.sdwebui_base_url nos dois bancos: "http://127.0.0.1:7860"
```

Backup desta troca: `/home/caio/aidungeon-backups/forge-20261019T025223Z`.

## Imagem no ComfyUI: FLUX.2 Klein ativo

O provider entregue é `image.provider="comfyui"` com
`image.providers.comfyui.engine="flux2_klein"`. O cliente fala `POST /prompt`,
`GET /history/{id}` e `GET /view`; o grafo oficial usa UNET FP8, CLIP Qwen3 4B,
VAE Flux2, `Flux2Scheduler` com 4 passos e `ReferenceLatent` para as âncoras.
Instalação reproduzível, com URLs e SHA256 fixados:

```bash
bash deploy/vm/install_flux2_klein.sh
```

### FineView opcional

Com `engine="qwen"`, o grafo FineView usa `UNETLoader`, CLIP `qwen_image` em CPU, `TextEncodeQwenImage21` para identidades, `ModelSamplingAuraFlow` shift 1.31 e `ManualSigmas` oficial com oito passos no `SamplerCustom` euler.

No Klein, largura e altura são alinhadas para baixo em múltiplos de 16 antes de
montar o grafo e calcular a chave de cache: por exemplo, uma âncora legada de
860×820 gera 848×816. O engine Qwen não passa por esse ajuste.

Arquivos e hashes obrigatórios:

| Arquivo em `/home/caio/ComfyUI/models/` | Bytes | SHA256 |
|---|---:|---|
| `diffusion_models/fineviewQWEN_qw21TurboFixed_3299367.safetensors` | 7116801326 | `7ba6c0774c233540ef6ea0ea3971acf3cbf403f70bd3672af57eaca00c33578e` |
| `text_encoders/qwen3vl_8b_int8_convrot.safetensors` | 9350798360 | `8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f` |
| `vae/texture_fix_vae_for_qwen_image_2.1_bf16.safetensors` | 675509688 | `36f56608b02077a50a08ea3dbcdb88351298ceba49948f41f9f87186378e6908` |

Downloads (o FineView na Civitai exige `CIVITAI_API_KEY`):

```bash
cd /home/caio/ComfyUI
curl -fL -H "Authorization: Bearer $CIVITAI_API_KEY" \
  -o models/diffusion_models/fineviewQWEN_qw21TurboFixed_3299367.safetensors.part \
  'https://civitai.com/api/download/models/3407540?fileId=3299367'
curl -fL \
  -o models/vae/texture_fix_vae_for_qwen_image_2.1_bf16.safetensors.part \
  https://huggingface.co/madebyollin/texture-fix-vae-for-qwen-image-2.1/resolve/main/texture_fix_vae_for_qwen_image_2.1_bf16.safetensors
curl -fL \
  -o models/text_encoders/qwen3vl_8b_int8_convrot.safetensors.part \
  https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/text_encoders/qwen3vl_8b_int8_convrot.safetensors
# Conferir os três SHA256 da tabela antes de remover o sufixo .part.
```

A unit efetiva na VM é a de usuário
`/home/caio/.config/systemd/user/comfyui.service`
([`comfyui.user.service`](comfyui.user.service)): `MemoryHigh=20G`,
`MemoryMax=24G`, `MemorySwapMax=4G`. O limite antigo de 12 GiB prendia o
FLUX em reclaim e uma imagem levou 10m52s. `deploy/vm/comfyui.service` é a
alternativa de sistema, instalada como `/etc/systemd/system/comfyui.service`.
O ComfyUI escuta somente em `127.0.0.1:8188`. Antes do primeiro retrato,
`GET /system_stats` deve responder e os três arquivos precisam ter os hashes
acima. `clip_device = "cpu"` mantém o Qwen3-VL 8B INT8 fora da VRAM; UNET FP8 e
VAE dividem a L4 com narrador e voz.
`--vram-headroom 2` mantém 2 GB de folga para o VAE do LTXV. Em 29/10/2026,
FLUX terminou em 24,802 s com 2.264 MiB livres e LTXV em 35,528 s com 1.248
MiB livres; ambos acima do piso de 900 MiB e sem crescimento de swap.

Antes de `systemctl start comfyui`, verifique `ss -ltnp 'sport = :8188'`. Se um
ComfyUI manual já estiver escutando, encerre esse processo primeiro; a unit não
deve ficar reiniciando por `Port 8188 is already in use` enquanto a API responde
na outra instância. Depois do start, confirme `systemctl is-active comfyui` e
`/system_stats` novamente.

O provider efetivo pode ser trocado via `PUT /api/settings/image` ou nos dois
bancos, somente depois dos hashes e do smoke do grafo:

```bash
for DB in /home/caio/aidungeon/data/aidungeon.db \
          /home/caio/aidungeon-staging/data/aidungeon.db; do
  sqlite3 "$DB" "INSERT INTO settings(key,value) VALUES('image.provider','\"comfyui\"') \
    ON CONFLICT(key) DO UPDATE SET value=excluded.value;"
  sqlite3 "$DB" "INSERT INTO settings(key,value) VALUES('image.providers.comfyui.engine','\"flux2_klein\"') \
    ON CONFLICT(key) DO UPDATE SET value=excluded.value;"
done
```

Para ativar o FineView, usar `image.provider="comfyui"` e
`image.providers.comfyui.engine="qwen"`. No rollback para Forge, devolver
`sdwebui`, parar o ComfyUI e subir o Forge. Não reiniciar llama-swap nem
`abz-voice-staging`. Forge e ComfyUI não devem medir VRAM ao mesmo tempo.

## Vídeo real: LTXV 2B distilled

O job `scene_clip` anima uma imagem já salva e devolve MP4 H.264 de 121 frames
a 24 fps (aproximadamente 5 s), em 768×448 ou 448×768, 8 passos, CFG 1. O
default é `ltxv-2b-0.9.6-distilled-04-25.safetensors` com o T5 FP8. Na L4 da
VM, o benchmark real gerou 121 frames em 35,25 s; o Wan anterior levava cerca
de 13 min. Wan 2.2 TI2V fica opt-in (`video.engine=wan`, clip UMT5, 20 passos,
CFG 5, 1280×704). Moody, DesireX e Stable Yogi são checkpoints de imagem.

Instalação do default, com hashes pinados:

```bash
bash /home/caio/aidungeon/deploy/vm/install_ltxv_video.sh
sudo systemctl restart comfyui
```

O Wan opt-in continua em `install_wan_video.sh`: `Wan2.2-TI2V-5B-Q8_0.gguf`
(5,40 GB), UMT5 FP8 (6,74 GB), VAE Wan 2.2 (1,41 GB) e ComfyUI-GGUF. Total:
13,55 GB. Não instalar os três checkpoints Civitai junto sem liberar disco.

Antes do clipe, com provider de imagem sdwebui, o worker descarrega o
checkpoint do Forge local e o ComfyUI recebe `/free` antes e depois do job.
Provider `comfyui` não chama `/free`: o próprio Comfy troca o modelo e o
clipe seguinte reusa o que ficou carregado. Narrador e voz continuam ativos.
Não enviar prompts de outro cliente ao mesmo ComfyUI durante o clipe:
`/interrupt` e `/free` são globais. O próximo job SDXL recarrega o Forge sob demanda.

Com `video.auto_scene=true` e `video.auto_portraits=true`, a conclusão de um
backdrop ou retrato do elenco atual enfileira o respectivo clipe sem outra
chamada de LLM. Retratos de lote/offscene ficam estáticos. O follow-up nunca
cancela um clipe manual ativo na mesma fonte; cena usa prioridade 3 e retrato
automático prioridade 7, depois de lotes, vida dos NPCs e `card_assets`. Uma nova ação, continuação ou retry preempta somente
clipes automáticos pendentes/ativos (`preempted for a new action`), preservando
os manuais. Desligue as duas flags se o LTXV não estiver instalado.

### Turnaround: vistas pintadas uma a uma e giro 360° do Wan 2.2

O `character_turnaround` pinta, cada um com a foto do card primeiro e a roupa
travada (`outfit_lock`) literal: o mestre (672×1152, referência = âncora) e,
a partir dele, frente, perfil e costas de corpo inteiro (672×1152) e um
close-up de cabeça e ombros (768×1024; só as peças visíveis da trava, senão
o modelo abre o quadro para meio corpo). Cada pintura passa por uma checagem
barata (figura sobre o fundo + YuNet): vazia, outra figura, pés/cabeça
cortados, rosto onde não devia (costas) ou faltando (frente), close-up que
virou meio corpo; falhou, mais uma semente. A ficha (mestre, perfil, costas,
close-up, 1792×768) e a folha 2×2 (896×1536) são montadas com Pillow em grade
fixa; o giro imediato (ffmpeg/libx264) cruza frente, perfil, costas e perfil
espelhado. Cerca de 40–65 s na L4.

Depois o `turnaround_clip` roda o Wan 2.2 TI2V 5B Q8 em 448×768, 121 frames,
20 passos, CFG 5, com o mestre fixo no primeiro e no último latente (nodes do
core: `ReplaceVideoLatentFrames` + máscara de ruído), então o giro tem de
voltar à frente. O portão lê a linha do tempo do rosto (YuNet): volta
completa = o rosto some de um lado e volta do outro; meia-volta desfeita ou
vai-e-volta são recusados. O clipe é cortado no primeiro retorno à frente
(loop sem salto). Também recusa fundo que muda fora da faixa da figura,
formas soltas, saltos de área e perda de nitidez (fantasma). Até 3 sementes;
senão fica o giro das vistas. Desde 12/11/2026 também recusa o giro que fica
de costas em mais de 60% do loop (`_BACK_SHARE`) ou que volta à frente sem
mostrar o outro perfil (`no_return_side`): em produção um clipe parou nas
costas em 73 de 113 quadros e estalou de volta. Qualquer imagem nova ou ação preempta o giro e
ele volta ao fim da fila (no máximo 3 vezes). Medido em 11/11/2026: 156–200 s
por semente, pico de 21–22,5 GB na placa inteira com o narrador carregado.
Personagem de máscara (caveira) tem a linha do tempo do rosto ruidosa: o
portão tende a recusar e fica o giro das vistas.

`video.turnaround` sobrescreve qualquer chave; `{"engine": "none"}` desliga.

Se as três sementes caem, o giro volta à fila em rodadas novas (10 e 30 min
depois, no máximo 3 rodadas, sementes novas) por `payload.not_before`, que o
worker respeita; continua preemptável e de prioridade mais baixa.

### A referência manda (`look_lock`)

O narrador (llama-server com `--mmproj`) lê uma vez, a temperatura 0, até 5
fotos enviadas do card (sem foto, a âncora) e grava em `look_lock` cabelo
(cor, reflexo, textura, comprimento por marco do corpo), óculos, pele, rosto,
porte e as peças de roupa que a foto principal mostra, com a foto do rosto
mais nítido. Os traços entram literais no turnaround, nos retratos e na
abertura do See e do fundo (para todo o elenco; o See lê quem ainda não tem
look). A trava de roupa copia as peças visíveis e o LLM só completa as
outras com cor/lavagem/corte exatos. As pinturas do turnaround usam semente
fixa por card, vista e tentativa. Roupa de cena e nudez trocam só a roupa.

Leitor v9 (12/11/2026), calibrado com personagens de teste 100% sintéticos
(fotos geradas pelo próprio Flux, cards "Marina Teste" e "Bruno Teste" na
aventura "A Floresta dos Espelhos" do staging): cada chave oferece uma
escala em vez de um exemplo só, porque o leitor copiava o exemplo (chanel no
queixo lido como "just past the shoulders"). Estampa com palavras legíveis
vem entre aspas e o Flux a pinta certa; letras ilegíveis deixam a peça lisa;
a vista de costas recebe a peça sem a estampa; óculos não entram nos
acessórios. Na cena com várias pessoas a linha de cada uma encolhe por
traços inteiros (`scene._shrink_look`), nunca no meio de um traço, e o
worker do fundo lê o look que falta no elenco (`jobs._read_missing_looks`)
para o próximo fundo: depois de um bump de `LOOK_VERSION` ninguém tem look
até a primeira leitura.

Cena com elenco no ComfyUI (12/11/2026). O Flux2 roda em CFG 1, ignora o
negativo e pinta o que o texto do lugar descreve, então "no other people"
não bastava. Três camadas, todas em `image_client.generate_image` quando o
pedido traz `expected_people` e referências:

1. O texto do lugar perde a multidão (`scene.uncrowded`: "busy", "full of
   patrons", "where merchants shout…") e o prompt diz em termos positivos
   que o elenco está sozinho ali (`scene._alone_there`).
2. `_without_extra_people`: se sobram rostos do tamanho do elenco (um See
   de produção saiu com 4 pessoas para 3), pinta de novo com outra semente,
   até 2 vezes, e fica a pintura com menos gente a mais.
3. `_without_bystanders`: se ainda há mais rostos que o elenco (o detector
   também olha a imagem ampliada 2x, para achar rosto de ~15 px), a própria
   imagem volta como primeira referência, com as referências do elenco
   depois, e o pedido de tirar quem está ao fundo. Até 3 tentativas; a
   edição só vale se o elenco continua inteiro e os rostos a mais diminuem.

Medido no staging com o elenco sintético numa "feira movimentada": antes,
6 de 6 cenas com feirantes ao fundo; depois, 6 de 6 só com o elenco (uma com
um vulto desfocado ao longe). Custo: 22–39 s por cena, contra 10 s.

A conferência das vistas do turnaround não chama mais de `extra_figure` a
pessoa partida em duas formas empilhadas (camiseta da cor do fundo).

### O See obedece o pedido e as imagens seguem a história (12/11/2026)

Medido com turnos reais no staging, só com os personagens sintéticos:

- **Elenco pelo pedido.** Na cena comum, se o pedido do See nomeia alguém, a
  pintura mostra quem foi nomeado (`images._painted_cast`); o protagonista
  só entra se o pedido fala dele ("eu", "comigo", o nome). Sem nomes vale o
  momento narrado e o corte guarda os citados por último. A recusa (menor,
  pessoa real) continua decidida sobre o elenco inteiro da cena.
- **Roupa e marcas do momento.** A crônica grava `current_outfit` em inglês e
  as marcas visíveis; o See ainda lê a roupa de agora direto do trecho e do
  pedido (`images._story_outfits`, só quando o texto fala de roupa), para a
  imagem tirada segundos depois da narração já mostrar a roupa nova. O
  estado vai na linha de cada pessoa, depois do primeiro traço, e uma frase
  curta faz o texto vencer a roupa da referência. O fundo de cena usa o
  mesmo estado gravado.
- **Criaturas.** Elenco misto: gente vestida e só o bicho leva a pelagem.
  "cobra um preço" não é cobra; lobo, urso, raposa etc. só contam quando o
  retrato diz o animal ou o nome da criatura é o animal.
- **Pós-turno.** A crônica tem 150 s (45 s não cabiam o JSON com a placa
  pintando) e uma segunda tentativa depois da janela do disjuntor; a
  avaliação de consequências aproveita a resposta cortada no teto de tokens;
  as leituras de look usam a role `assets` e não ocupam mais o slot do juiz
  do turno; o construtor do See tem 45 s e o juiz, 15 s.
- **Giro 360° só com o jogo parado.** Com o Wan na placa o narrador caía de
  60 para 8 tok/s e a crônica se perdia. O `turnaround_clip` só sai da fila
  depois de `TURNAROUND_IDLE_S` (300 s) sem ação nem imagem pedida
  (`AIDUNGEON_TURNAROUND_IDLE_S` troca o valor), cede a placa a fundo, See e
  clipe de cena, e o `/interrupt` é repetido enquanto o prompt cancelado
  ainda roda.
- **Narrador.** `dry_penalty_last_n = -1` (gravado nas configurações) fazia
  o llama.cpp upstream responder HTTP 400 e nenhum turno avançava; negativo
  vira o tamanho do contexto.
- **Edição dos figurantes.** Não nomeia mais coisas de cidade e é descartada
  se mudar mais de 12% da imagem (`_EDIT_MAX_SHIFT`): uma delas tinha
  trocado uma floresta por uma rua de lojas.

Smoke do executor, sem gerar uma imagem:

```bash
curl -fsS http://127.0.0.1:8188/system_stats
```

## Juiz de NPCs, lugar sem cartão e elenco (13/11/2026)

- **Juiz de NPCs (`turn_gate`).** Com quatro NPCs na cena levava 28 s (5,2 mil
  tokens de entrada, 620 de resposta) contra 15 s de prazo, e o turno seguia sem
  a decisão. Entrada cortada (fichas, memórias e consequências repetidas),
  resposta limitada a duas reações e duas mudanças de relação: 8 a 13 s
  sozinho, prazo de 25 s. O log só registra chamada auxiliar que falha.
- **Lugar sem cartão (`scene_spot`).** A história entra numa cabana, caverna ou
  barco que não tem cartão: o See e o fundo pintam esse ponto. O texto narrado
  aceito é lido na hora (`detect`) e o registro pós-turno grava o ponto em
  `ui_state["scene_spot"]`. Um lugar que tem cartão continua mandando.
- **Roupa de cada um.** Quando a história troca a roupa de alguém, quem não
  trocou também recebe a própria roupa por escrito: em 6 fundos de quatro
  personagens, 3 saíram certos antes e 5 depois.
- **Animal é animal.** Lobo, urso, cão, ave no elenco são contados e descritos
  como animal ("3 people and 1 animal"); o contador de rostos espera só os
  rostos humanos.
- **Personagem repetido.** Com o reconhecedor SFace do OpenCV Zoo em
  `<pasta do banco>/models/face_recognition_sface_2021dec.onnx` (37 MB, fora do
  git), a pintura em que uma referência aparece em dois rostos é refeita com
  outra semente. Sem o arquivo a conferência é pulada. Baixar com:
  `curl -L -o data/models/face_recognition_sface_2021dec.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx`
- **Fatos repetidos (`text_facts`).** Fichas e consequências não guardam a mesma
  frase duas vezes, nem roupa e postura do momento, e o corte é por frase.
- **Limite conhecido.** Um curativo num braço coberto pela roupa ainda é pintado
  no braço nu de quem está ao lado em parte das cenas (2 de 4 certas com o nome
  do dono na marca; 0 de 4 sem).

Testes: na VM, fora da rede dos serviços, com
`~/aidungeon-wip/run_tests.sh ../tests` (`unshare -r -n`, `TMPDIR=/dev/shm`).

## A1111: memória

Sem tcmalloc o A1111 crescia até ~20 GB de RSS e empurrava 11 GB para o swap.
O `webui.sh` faz `LD_PRELOAD` do tcmalloc sozinho quando a lib existe:

```bash
sudo apt-get install -y libtcmalloc-minimal4t64
journalctl -u sd-webui | grep -i tcmalloc     # "execute LD_PRELOAD=...libtcmalloc_minimal.so.4"
```

Com ele, o anon fica em ~9 GB e o drop-in
[`sd-webui-memory.conf`](sd-webui-memory.conf) (em
`/etc/systemd/system/sd-webui.service.d/memory.conf`) segura o resto:
`MemoryHigh=12G`, `MemoryMax=14G`, `MemorySwapMax=2G`, `Restart=always`.
Medido na G1: 1024² em 20 passos leva 37,7 s a frio e 15,2 s quente, sem swap e
sem evento `max`/`oom` em `memory.events`. Sem tcmalloc o render trava sob o
`MemoryHigh`; se o pacote sumir, tire o drop-in até reinstalar.

## llama-server (G2)

Unit `/etc/systemd/system/llama-server.service` (root, modo 600 enquanto a
chave estiver na linha de comando; a G8 troca por `--api-key-file`). Desde
4 dez 2026 o narrador roda o upstream `ggml-org/llama.cpp` `b12994-c3e91d61a`,
em `/home/caio/llama.cpp-qwen4` (worktree do clone
`/home/caio/llama.cpp-hybrid-cache-test`), o primeiro build com a arquitetura
`qwen4`. As units `llama-embeddings` e `llama-aux` continuam no build de
11 nov, `b12296-1648d6411`, em `/home/caio/llama.cpp-upstream`.

```ini
ExecStart=/home/caio/llama.cpp-qwen4/build/bin/llama-server --host 0.0.0.0 --port 1234 \
  -t 8 --threads-batch 16 -np 5 --kv-unified -cram 0 --ctx-checkpoints 8 --metrics \
  -c 131072 -ctk q8_0 -ctv q8_0 -b 2048 -ub 1024 --api-key <chave> -rea auto -fa on \
  --tools all --jinja -m /home/caio/models/qwen4/OpenUncensored_Qwen4-35B-A3B-Uncensored-IQ4_XS.gguf \
  --mmproj /home/caio/models/qwen4/mmproj-Qwen4-35B-A3B-F16.gguf \
  --n-gpu-layers 99 -lm none --lazy-mode on -cmoe --moe-cache-mib 3072 --image-min-tokens 1024
```

A unit chama `/usr/local/sbin/llama-narrator-start` (do root), que monta essa
linha. O starter do Qwen3.6 (`IQ4_XS`, `-cmoe --moe-cache-mib 4096`, build de
11 nov) está em `/usr/local/sbin/llama-narrator-start.qwen36.bak` e os
arquivos dele continuam em `/home/caio`: voltar é copiar o `.bak` por cima e
reiniciar a unit. O `.iq2.bak` (Qwen3.6 `IQ2_M`) não serve mais: o arquivo
`IQ2_M` foi apagado em 30 nov. O catálogo do jogo
(`config/runtime_models.json`) segue com o Qwen3.6 `IQ2_M`
(`Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-IQ2_M.gguf`, com o
`mmproj-Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-f16.gguf`) como narrador
padrão para as outras máquinas; o Qwen4 é escolha desta VM.

| Flag | Por quê |
|---|---|
| `-cmoe --moe-cache-mib 3072` | todos os experts na RAM (16,9 GB pinados com o Qwen4 `IQ4_XS`) e um cache de 3 GiB na GPU para os mais usados (`docs/moe-cache.md` do llama.cpp). Com 4 GiB o Qwen4 ganha 2 tok/s e custa mais 1,1 GB de VRAM (tabela de 4 dez abaixo) |
| `--lazy-mode on` | a tabela de n-gramas do Qwen4 (`per_layer_token_embd`, 11,5 GB) é lida do SSD sob demanda em vez de ir para a RAM; vale mesmo com `-lm none` |
| `-lm none` | substitui o `--no-mmap`, que o upstream removeu. Sem mmap os experts ficam em memória pinada e o upload para o cache usa a banda toda do barramento |
| `-np 5 --kv-unified` | slots 0–3 do app (contrato C1) e o 4 para clientes sem `id_slot`; o KV unificado divide os 131072 tokens entre eles |
| `-cram 0` | sem prompt cache no servidor: era ele que disparava o livelock #28280; também libera ~7 GB de RAM |
| `--ctx-checkpoints 8` | o padrão é 32 checkpoints de ~63 MiB por slot |
| `-ub 1024` | prompt 1290 tok/s contra 913 com 512; o 2048 (1596 tok/s) estoura o pico de VRAM com SDXL até a G6 |
| `--metrics` | `/metrics` para a G10 |

Medições e decisões em `docs/vm_runbooks/phase5_slots_record.md`. Backups da
unit: `llama-server.service.v090.bak` (original), `.g2-np2.bak` (`-np 2`) e
`.pre-upstream.bak` (fork `Indras-Mirror/llama.cpp-turboq-mtp`, `-ncmoe 24
--no-mmap`; o binário do fork continua em `/home/caio/llama.cpp-turboq-mtp`).
`llama-embeddings` e `llama-aux` têm o mesmo `.pre-upstream.bak`.

Medido em 11 nov 2026 na L4, com ComfyUI e voz carregados, thinking desligado,
prompt de 4,3 mil tokens sem cache e 300 tokens gerados (mediana de 3):

| Build e flags | VRAM | geração | prompt |
|---|---:|---:|---:|
| fork, `-ncmoe 24` (anterior) | 10600 MiB | 27,5 tok/s | 861 tok/s |
| upstream, `-ncmoe 24` | 10524 MiB | 25,3 tok/s | 1058 tok/s |
| upstream, `-ncmoe 24 --moe-cache-mib 1024` | 11566 MiB | 64,0 tok/s | 1165 tok/s |
| upstream, `-ncmoe 24 --moe-cache-mib 2048` | 12590 MiB | 67,0 tok/s | 1277 tok/s |
| upstream, `-cmoe --moe-cache-mib 2048` | 8656 MiB | 62,2 tok/s | 883 tok/s |
| **upstream, `-ncmoe 32 --moe-cache-mib 2048`** | 10622 MiB | 65,9 tok/s | 1028 tok/s |

Turno com a narrativa no slot 0 (4 mil tokens em cache, 200 gerados) e
auxiliares de 3 mil tokens sem cache, tempo de parede do turno inteiro:

| Build e flags | sozinha | + 2 auxiliares | + 3 auxiliares |
|---|---:|---:|---:|
| fork, `-ncmoe 24` (anterior) | 8,2 s | 19,0 s | 25,1 s |
| upstream, `-ncmoe 32 --moe-cache-mib 2048` | 3,6 s | 11,9 s | 16,5 s |

No `tools/bench_slots.py`, a linha "narrativa >= 13 tok/s com 3 auxiliares"
falha com o build novo (5,9 tok/s): ela lê o `predicted_per_second` do slot
enquanto os lotes de prompt das auxiliares ocupam a GPU. O turno inteiro
termina antes, como na tabela acima. O `-cmoe --moe-cache-mib 2048` é a opção
para devolver ~2 GB de VRAM ao ComfyUI com a mesma geração e o prompt de antes.
O RSS do llama-server sobe de 7,9 GB para 9,8 GB com 32 camadas na RAM.

**27 nov 2026: narrador em 4 bits (`IQ4_XS`).** Mesmo modelo, arquivo de
17,4 GiB no lugar do `IQ2_M` de 10,9 GiB. Medido na L4 com ComfyUI e voz
carregados, contexto 131072, mesmo prompt e método da tabela de 11 nov:

| Arquivo e flags | VRAM | geração | prompt | experts na RAM | RAM disponível |
|---|---:|---:|---:|---:|---:|
| `IQ2_M`, `-ncmoe 32 --moe-cache-mib 2048` (anterior) | 8746 MiB | 64,0 tok/s | 1007 tok/s | 8,3 GB | 14,9 GB |
| `IQ4_XS`, `-cmoe --moe-cache-mib 2048` | 7102 MiB | 43,9 tok/s | 556 tok/s | 16,5 GB | 6,5 GB |
| **`IQ4_XS`, `-cmoe --moe-cache-mib 4096`** | 9150 MiB | 57,7 tok/s | 627 tok/s | 16,5 GB | 7,2 GB |
| `IQ4_XS`, `-ncmoe 32 --moe-cache-mib 2048` | 10364 MiB | 47,0 tok/s | 665 tok/s | 13,3 GB | 10,6 GB |

O cache de 4 GiB compensa os experts maiores: com 2 GiB cabem menos deles na
placa e a geração cai para 44 tok/s. O prompt sem cache fica ~38% mais lento
que no `IQ2_M` (cada lote sobe experts maiores para a GPU). A RAM para os
16,5 GB pinados veio do Forge desligado. O `Q4_K_M` (19,7 GiB) pediria mais
~2,3 GB pinados e deixaria menos de 5 GB disponíveis com o ComfyUI no ar; não
foi adotado. `--moe-cache-cpu-share` não foi ajustado: com `-lm none` os
experts já ficam pinados e a própria documentação diz que a parcela de CPU
raramente ajuda nesse caso.

Carga no staging com o `IQ4_XS` no ar: giro 360° (mestre e vistas) em 60 s
com pico de 22,5 GB na placa inteira, clipe Wan com pico de 21,8 GB e RAM
disponível nunca abaixo de 7,1 GB; nenhum job falhou por memória. Narração
pedida durante a geração de imagem: 29,8 tok/s.
Embeddings: cosseno 0,9994 a 0,9996 contra o build anterior, mesma dimensão.
Rollback: copiar o backup por cima, `sudo systemctl daemon-reload` e
`sudo systemctl restart llama-server` (~30 s para carregar o modelo). Reinicie
só com os slots ociosos (`GET /slots`), fora do horário de jogo.

**4 dez 2026: narrador Qwen4-35B-A3B Uncensored.** Arquivo
`OpenUncensored_Qwen4-35B-A3B-Uncensored-IQ4_XS.gguf` (32,2 GB, quant do
bartowski sobre a edição da OpenUncensored: ablação direcional em 78 tensores
do Qwen4 oficial) e `mmproj-Qwen4-35B-A3B-F16.gguf` (da Unsloth; o encoder de
visão é o mesmo do oficial), em `/home/caio/models/qwen4`, conferidos por
SHA-256 contra o Hugging Face. Dos 32,2 GB, 11,5 GB são a tabela de n-gramas,
que fica no SSD. Medido na L4 com ComfyUI e voz carregados, contexto 131072,
mesmo prompt e método das tabelas acima:

| Modelo e flags | VRAM | geração | prompt | RAM disponível |
|---|---:|---:|---:|---:|
| Qwen3.6 `IQ4_XS`, `-cmoe --moe-cache-mib 4096` (anterior) | 9140 MiB | 55,9 tok/s | 589 tok/s | 4,4 GB |
| Qwen4, `-cmoe --moe-cache-mib 4096` | 11572 MiB | 42,5 tok/s | 545 tok/s | 3,8 GB |
| **Qwen4, `-cmoe --moe-cache-mib 3072`** | 10488 MiB | 40,5 tok/s | 511 tok/s | 3,9 GB |
| Qwen4, `-cmoe --moe-cache-mib 2048` | 9464 MiB | 35,7 tok/s | 485 tok/s | 3,9 GB |
| Qwen4, 4096 + `--moe-cache-cpu-share 0.5` | 11494 MiB | 36,4 tok/s | 531 tok/s | 3,9 GB |
| Qwen4, 4096 + `--spec-type draft-mtp --spec-draft-n-max 1` | 13098 MiB | 38,5 tok/s | 491 tok/s | 2,9 GB |
| Qwen4, 4096 + `--spec-type draft-mtp --spec-draft-n-max 2` | 13106 MiB | 32,5 tok/s | 509 tok/s | 2,8 GB |

O Qwen4 é ~25% mais lento que o Qwen3.6 nesta placa e pede mais VRAM para o
mesmo cache. O MTP (a cabeça de previsão de vários tokens que vem dentro do
GGUF) piora: com o sampler do jogo só 31% a 62% dos rascunhos são aceitos, e
ele custa 1,5 GB de VRAM. A tabela de n-gramas não é um modelo de embeddings
de busca: as memórias continuam no `Qwen3-Embedding-0.6B`.

Sonda como o jogo usa o servidor (`~/qwen4-swap/probe.py`): narração sem
thinking, JSON por schema, chamada de ferramenta, visão e 4 pedidos juntos
passaram; 0 recusa em 8 cenas adultas (igual ao Qwen3.6 Uncensored); 18
narrações em português sem caractere de outro alfabeto. Turno real no staging
com See, crônica e fundo de cena: tudo concluiu, pico de 22472 MiB na placa
inteira e RAM disponível mínima de 2,0 GB. No mesmo turno o `turn_gate` (prazo
de 25 s) e as `choices` (15 s) estouraram uma vez cada; isso já acontecia com
o Qwen3.6 e fica mais frequente com o modelo mais lento.
Rollback: `sudo cp -p /usr/local/sbin/llama-narrator-start.qwen36.bak
/usr/local/sbin/llama-narrator-start` e `sudo systemctl restart llama-server`
(com o `slot-watchdog.timer` parado durante a troca).

`sim_intent`, `turn_check` e `turn_gate` têm slots e prioridades próprios;
check e gate do mesmo turno rodam em paralelo antes do narrador. A checagem de
`say` usa somente bloqueadores determinísticos. O heartbeat de jobs e o reaper
independente impedem que geração abandonada retenha a fila; imagens preemptam
clipes automáticos, nunca clipes manuais.

O auxiliar CPU opcional é instalado por `deploy/vm/install_qwen_aux.sh` e
`deploy/vm/llama-aux.service` (127.0.0.1:1240, sem VRAM). Sem
`llm.scheduler.role_overrides`, todos os papéis continuam no 35B. Só preencher
os overrides depois de `tools/eval_turn_aux.py` passar na equivalência e nos
limites de RAM/swap; desligar a unit e esvaziar os overrides no rollback.

## Embeddings e VRAM

`llama-embeddings.service` roda com `--n-gpu-layers 0`, mas o CUDA reserva
~700 MiB (646 a 698 MiB medidos) e faz os lotes na GPU. Com as duas linhas
abaixo fica em 0 MiB:

```ini
Environment=CUDA_VISIBLE_DEVICES=
ExecStart=... --n-gpu-layers 0 --device none ...
```

A unidade versionada `deploy/vm/llama-embeddings.service` aplica as duas linhas.
Em 29/10/2026 ela foi reativada permanentemente: `/health` respondeu 200, o
processo de embeddings saiu de 698 MiB para 0 MiB de VRAM e caiu de 9,4 GB
para 1,7 GB de RSS depois do restart. O Forge legado foi parado por não ser o
provider ativo, liberando mais 6,9 GB de RAM e 402 MiB de VRAM. `MemAvailable`
subiu de 3,1 GB para 15 GB antes do restart do ComfyUI.

## Watchdog de slots

Reinicia o llama-server quando um slot fica preso (#28280). Instalação:

```bash
# na máquina local
scp tools/slot_watchdog.py deploy/vm/slot-watchdog.service deploy/vm/slot-watchdog.timer \
    caio@vm.groupabz.com:/tmp/
# na VM
sudo install -o root -g root -m 755 /tmp/slot_watchdog.py /usr/local/sbin/slot_watchdog.py
sudo install -o root -g root -m 644 /tmp/slot-watchdog.service /tmp/slot-watchdog.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo /usr/bin/python3 /usr/local/sbin/slot_watchdog.py --env-file /home/caio/aidungeon/.env \
    --state-dir /tmp/wd-dry --dry-run && sudo cat /tmp/wd-dry/status.json   # lê os 5 slots?
sudo systemctl enable --now slot-watchdog.timer
```

Estado em `/var/lib/slot-watchdog/status.json`, que o app mostra em
`GET /api/health/llm` (`slots.watchdog`, caminho em
`scheduler.watchdog_status_path`). Os `--hint-file` da unit são as dicas de
narrativa parada do app principal e do staging. Versão anterior (sem dica) em
`slot_watchdog.py.g2.bak` e `slot-watchdog.service.g2.bak`. O journal da unit
só mostra reinícios (`warning`) e esperas (`notice`):
`journalctl -u slot-watchdog -p notice`. Desligar:
`sudo systemctl disable --now slot-watchdog.timer`.

## Segredos (`.env`)

| Variável | Como gerar |
|---|---|
| `LLM_API_KEY` | a chave do llama-server (diferente da senha SSH; ver G8) |
| `AUTH_USER` | usuário do login (ex.: `Caio`) |
| `AUTH_PASSWORD_HASH` | `python3 -c "import hashlib; print(hashlib.sha256('SUA_SENHA'.encode()).hexdigest())"` |
| `AUTH_SECRET` | `python3 -c "import secrets; print(secrets.token_hex(32))"` |

Sem as 3 variáveis de auth o app **fail closed**: todas as rotas `/api` respondem
401 e o login responde 503. Permissões: `chmod 600 /home/caio/aidungeon/.env`.

## Instalação do zero (outra máquina)

O `package_backend.ps1` gera `deploy\vm\aidungeon-backend.zip` (gitignored) com
`backend\`, `config\`, `.env.example`, a unit de exemplo
`aidungeon-backend.service` e o `Caddyfile`. Ajuste caminhos e porta da unit de
exemplo para o diretório escolhido; a referência é a unit acima.

## Hardening

## 5. Serviço systemd

```bash
sudo useradd -r -s /usr/sbin/nologin aidungeon        # usuário de serviço
sudo chown -R aidungeon:aidungeon /opt/aidungeon
sudo cp /opt/aidungeon/aidungeon-backend.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now aidungeon-backend
sudo systemctl status aidungeon-backend
journalctl -u aidungeon-backend -f                    # logs
```

O unit de exemplo (`aidungeon-backend.service`) roda como `aidungeon`, lê o
`/opt/aidungeon/.env` via `EnvironmentFile`, reinicia em falha e aplica
hardening básico (`NoNewPrivileges`, `ProtectSystem`, `ProtectHome`, `PrivateTmp`).
Ajuste `User`/caminhos se instalar em outro diretório.

## 6. Hardening e TLS

- **Auth já é obrigatória** no app (Bearer HMAC em todas as rotas `/api`, com
  throttle de 5 falhas → 60s de lockout no login).
- **VM atual (produção):** exponha só o nginx (8443). A porta 2122 (app) e a
  1234 (llama-server) não devem ficar abertas para a internet.
- **Firewall:** libere só o necessário.
  - Modo direto (HTTP na 8000): `sudo ufw allow 8000/tcp`.
  - Modo Caddy (recomendado): feche a 8000 para fora e libere 80/443
    (`sudo ufw allow 80,443/tcp`); o uvicorn pode então subir com
    `--host 127.0.0.1` (edite o `ExecStart` do unit).
- **TLS com Caddy** (opcional mas recomendado — frontend na Vercel é HTTPS e
  navegadores bloqueiam mixed content): instale o Caddy, copie o `Caddyfile`
  deste pacote, troque o placeholder `api.groupabz.com` pelo seu domínio
  (DNS apontando para a VM) e `sudo systemctl reload caddy`. O Caddy emite e
  renova o certificado sozinho.

## 7. Depois do deploy

1. Adicione o domínio da Vercel em `config/settings.json → cors_origins` na VM e
   reinicie o serviço (ver `docs/DEPLOY_VERCEL.md` §5).
2. Aponte `VITE_API_BASE_URL` do frontend para este backend (idem §3).
3. Backup: copiar `/opt/aidungeon/data/aidungeon.db` (com o serviço parado ou via
   `.backup` do sqlite3).

## 8. v0.9.0 — Modo Turbo

A VM já em uso não segue o layout `/opt` das seções 2–6: app em
`/home/caio/aidungeon`, venv em `backend/venv`, unit `aidungeon.service`
(`User=caio`, `Restart=always`). O llama-server é outro unit, do root:
`/etc/systemd/system/llama-server.service`.

Alvo do llama-server: `-np 2 -c 262144`. Com `-np` explícito o contexto por
slot é 131072 (`-c / 2`). O app corta `context_size` na leitura em
`llm.context_size_limits.max` (**106496**); valor maior no banco (ex.: 262144)
não é reescrito. Não há chave de slot em `settings.json`.

Pinning é automático. `llm_client` faz `GET {base}/props` (`base` = `llm.base_url`
sem o sufixo `/v1`, com a mesma `Authorization` do chat) e lê `total_slots`.
`cache_prompt: true` vai sempre. `id_slot` só entra se `total_slots >= 2`:
narrativa (stream) → 0, auxiliar (`chat_completion`) → 1. Menos de 2 slots,
HTTP ≠ 200, JSON inválido ou exceção → a chave é omitida (um `id_slot`
inexistente trava o llama.cpp até o timeout).

Ordem do deploy: **backup do SQLite, restart do llama-server, depois o
backend**. A migration `009_scenario_image_style.sql` (`scenarios.image_style`)
aplica no boot do backend; o backup tem de vir antes desse restart. O backend
só sobe depois do llama-server, para o primeiro `GET /props` já ver 2 slots.

Backup online (o serviço pode continuar no ar; API `sqlite3.backup`):

```bash
cd /home/caio/aidungeon && backend/venv/bin/python -c "import sqlite3; s=sqlite3.connect('data/aidungeon.db'); d=sqlite3.connect('data/aidungeon.db.bak-v090'); s.backup(d); d.close()"
```

llama-server (sudo — o unit é do root). O `sed` só troca `-np 1` /
`--parallel 1`. Confira que a linha já tem `-c 262144` e não apague
`--mmproj`, `-ctk q8_0` nem `-ctv q8_0`:

```bash
sudo cp /etc/systemd/system/llama-server.service /etc/systemd/system/llama-server.service.v090.bak
sudo sed -i -E 's/(^|\s)-np 1(\s|$)/\1-np 2\2/; s/--parallel 1\b/--parallel 2/' /etc/systemd/system/llama-server.service
sudo systemctl daemon-reload && sudo systemctl restart llama-server
```

Backend, sem sudo (`Restart=always` sobe de novo sozinho):

```bash
pkill -f 'uvicorn app.main:app'
```
## 9. A1111 na VM (sd-webui, porta 7860)

O WebUI não entra no zip. Na VM ele é o `sd-webui.service`, código em
`/home/caio/sd-webui`, flags `--medvram --no-half-vae --opt-sdp-attention`.
Checkpoint `epicrealismXL_vxviiCrystalclear.safetensors`, VAE
`sdxl-vae-fp16-fix.safetensors`.

Em 18/10/2026 o `txt2img` passou a responder HTTP 500 depois de um CUDA OOM.
A linha completa:

```text
RuntimeError: Expected all tensors to be on the same device, but found at least two devices, cpu and cuda:0! (when checking argument for argument index in method wrapper_CUDA__index_select)
```

O `send_me_to_gpu` (`modules/lowvram.py`) estourou no meio do `module.to(cuda)`
durante o `sample_dpmpp_2m` (pediu 20 MiB, sobravam 33,75 MiB; o PyTorch tinha
210,84 MiB reservados e fragmentados). O embedding de token do CLIP ficou na
CPU e o `input_ids` em `cuda:0`. Os pedidos seguintes morriam no
`index_select`, antes do sampler. `--medvram` ficou: no pico de 1344×768
sobraram 21 MiB, abaixo dos 2 GB exigidos para `--medvram-sdxl`.

Dois arquivos, já aplicados na unit. Não reiniciar o `llama-server`.

```bash
sudo cp deploy/vm/sd-webui-alloc.conf /etc/systemd/system/sd-webui.service.d/alloc.conf
sudo systemctl daemon-reload
# patch já está em /home/caio/sd-webui; para reaplicar:
patch -p1 -d /home/caio/sd-webui < deploy/vm/sd-webui-lowvram-device.patch
sudo systemctl restart sd-webui
```

Medido com o llama-server carregado (~14424 MiB) e o alocador
`expandable_segments:True`: 512² em 1 passo, HTTP 200, pico do A1111 5286 MiB
(304 MiB livres na placa); 1344×768 em 4 passos, HTTP 200, pico 5568 MiB
(21 MiB livres). Em idle o A1111 fica em ~300 MiB e a placa tem ~5286 MiB livres.

### Decisões de NPC com JevStyle

Na VM Linux, rode `bash deploy/vm/install_jev.sh` com o usuário do backend.
O instalador usa o checkout de llama.cpp em `~/llama.cpp-upstream` ou no caminho
passado como primeiro argumento. O serviço de usuário `aidungeon-jev` carrega
o GGUF Q4_K_M em CPU. O jogo consulta o modelo quando a ação cita o único NPC
presente e a checagem do mundo não tem impedimentos. Respostas abaixo de 0,65,
serviço ocupado ou indisponível seguem para o adjudicador habitual.

A API do turno informa `adjudication.decision_model` quando aplica a decisão.
Para desativar apenas em uma instância do backend, configure
`AIDUNGEON_JEV_SOCKET=` no ambiente do processo e reinicie essa instância.
