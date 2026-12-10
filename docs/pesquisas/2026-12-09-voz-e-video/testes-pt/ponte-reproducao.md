# Transferência de uma voz criada por descrição para português

O teste usa o VelvetVoice Mini para criar a voz de um NPC descrito em inglês. O VelvetVoice primeiro escolhe um perfil no índice de referências e aplica a emoção `calm`. Ele então lê uma frase inglesa conhecida com essa voz. O OmniVoice recebe o WAV dessa segunda fala, a transcrição inglesa e o texto de destino em português. Toda a inferência ocorreu offline na CPU do notebook.

A descrição escolhida pede um espírito do rio, um guardião antigo e amigável junto a uma ponte de pedra. Três descrições foram consultadas com Granite. As duas primeiras apontaram para perfis derivados de Emilia. A terceira apontou para o personagem sintético **Crystalline Sprite Storyteller** (`k200_age1_bg1`), confirmado pelo ID e nome na coleção TTS-AGI. Ele foi o único perfil sintetizado. O catálogo descreve uma voz aguda e juvenil, uma diferença em relação à idade sugerida para o guardião. A busca por descrição pode exigir escuta e nova seleção para chegar ao elenco desejado. [Perfil sonoro original](https://huggingface.co/datasets/TTS-AGI/moss-character-reference-voices/blob/main/audio/k200_age1_bg1.mp3) · [Origem das referências LAION e TTS-AGI](https://huggingface.co/datasets/laion/6k-diverse-reference-voices)

O desenho da voz gerou uma amostra intermediária de 4,80 s. O Velvet Mini usou essa amostra para ler *“The river is quiet tonight. Keep your lantern low and wait here beside the old stone bridge.”* O WAV enviado ao OmniVoice tem 6,72 s. O pré-processamento do CLI removeu silêncio e codificou 145 quadros de referência. [Ouvir a referência em inglês](ponte-referencia-en.wav) · [Ouvir em português](ponte-pt-01.wav)

Créditos pelas referências vocais a LAION e TTS-AGI, sob CC BY 4.0, e pelo VelvetVoice a Yatharth Sharma, com pesos CC BY 4.0 e código Apache 2.0. Esta pesquisa aplicou condicionamento pela descrição, ajuste de emoção e ressíntese em duas línguas. A conversão GGUF do OmniVoice usada pelo jogo declara CC BY-NC 4.0. [Dados TTS-AGI](https://huggingface.co/datasets/TTS-AGI/moss-character-reference-voices) · [Pesos Velvet](https://huggingface.co/YatharthS/VelvetVoice) · [Código Velvet](https://github.com/ysharma3501/VelvetVoice/tree/5207936520146cd2501cfb238fc994652a57f8fc) · [Pesos Omni](https://huggingface.co/Serveurperso/OmniVoice-GGUF) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

| Frase | Áudio | Tempo no CLI | Tempo nos 16 passos do modelo |
|---|---:|---:|---:|
| [01](ponte-pt-01.wav) | 3,09 s | 96,78 s | 91,50 s |
| [02](ponte-pt-02.wav) | 4,22 s | 117,64 s | 110,63 s |
| [03](ponte-pt-03.wav) | 4,66 s | 119,55 s | 111,84 s |

## Como reproduzir

Use Python 3.12 e os componentes do quadro abaixo. O `cache_dir` do Velvet recebe o bundle Mini e os dois arquivos de `voice_generator/`. O encoder de texto e o MioCodec usam o cache do Hugging Face. O MioCodec carrega também o WavLM Base+ do torchaudio. Nesta execução, esses arquivos foram baixados antecipadamente e as chamadas de inferência rodaram com `HF_HUB_OFFLINE=1`. [Biblioteca VelvetVoice](https://github.com/ysharma3501/VelvetVoice/tree/5207936520146cd2501cfb238fc994652a57f8fc) · [Busca e decodificação do perfil](https://github.com/ysharma3501/VelvetVoice/blob/5207936520146cd2501cfb238fc994652a57f8fc/velvet_tts/controls/search.py)

| Componente | Versão ou revisão |
|---|---|
| VelvetVoice Mini, índice e transformações | [YatharthS/VelvetVoice `6f00ac82`](https://huggingface.co/YatharthS/VelvetVoice/tree/6f00ac82c9e6035f69c069e7031ad3013116f39a) |
| Ambiente Python | 3.12.15, PyTorch 2.15.0+cpu, torchaudio 2.11.1+cpu, Pocket TTS 4.0.1, sentence-transformers 6.3.0, transformers 5.27.0, SoundFile 0.14.0 |
| Busca por descrição | [IBM Granite Small English R2 `2ab6fa8e`](https://huggingface.co/ibm-granite/granite-embedding-small-english-r2/tree/2ab6fa8ea2d674564defd37171ae19079b864b33) |
| Codec de voz | [MioCodec `f41765d4`](https://github.com/Aratako/MioCodec/tree/f41765d4d6f48649461fbb0c67add80169ce0f00) e [pesos `3a737f0d`](https://huggingface.co/Aratako/MioCodec-25Hz-24kHz/tree/3a737f0de2c6324cb2fe40c1fbd1056c7add423d) |
| Encoder carregado pelo MioCodec | [WavLM Base+ para torchaudio](https://download.pytorch.org/torchaudio/models/wavlm_base_plus.pth), SHA-256 `136a3e720c04f2c77bf7a4dc6a3868b14d5a2c145a988114b733cb1a8428be98` |
| OmniVoice | [CLI `886fc07`](https://github.com/ServeurpersoCom/omnivoice.cpp/tree/886fc079838ca7400cb2b42b36e2a65aa1daabe8), GGML `f3bc650`, [modelo e codec Q8_0](https://huggingface.co/Serveurperso/OmniVoice-GGUF/tree/017094167b5c9ed565a5076ac9b3b93c5ecf5c73) com SHA-256 conferido no [catálogo do jogo](../../../../config/voice_models.json) |

A preparação do CLI usa uma cópia temporária do repositório OmniVoice. Após `git submodule update --init --recursive`, aplique o [patch do jogo](../../../../voice_server/omnivoice-ref-rvq.patch) para habilitar `--num-step`. A versão fixada escolhe automaticamente metade das CPUs lógicas. No checkout temporário usado para a medição, a função `backend_cpu_n_threads()` em `src/backend.h` teve o retorno limitado a quatro com `return n > 4 ? 4 : (n > 0 ? n : 1);`. Compile com `cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=OFF` e `cmake --build build --target omnivoice-tts -j 2`.

O trecho abaixo recria a referência a partir da descrição efetivamente selecionada no JSON. A transcrição escrita em `ref-en.txt` é passada ao OmniVoice junto com o áudio.

```python
import json
from pathlib import Path
import random

import numpy as np
import soundfile as sf
import torch
from velvet_tts import VelvetVoice

medidas = json.loads(Path("ponte-metricas.json").read_text())
random.seed(42)
np.random.seed(42)
torch.manual_seed(42)
torch.set_num_threads(2)
torch.set_num_interop_threads(1)
velvet = VelvetVoice(load_mode="voice_gen", bundle="mini", device="cpu",
                     cpu_threads=2, codec="24k", flow_gain=1.0, cache_dir="velvet_assets")
descricao = medidas["description_en"]
perfil = velvet.voices.search(descricao, top_k=1)[0]
assert perfil.voice_id == medidas["voice_index_id"]
voz = velvet.generate_voice(description=descricao, emotion="calm",
                            emotion_strength=0.5, save_path="voz-desenhada.wav")
ingles = medidas["reference_en_text"]
blocos = list(velvet.stream(ingles, voice=voz, chunk_frames=4))
sf.write("ponte-referencia-en.wav", torch.cat(blocos).reshape(-1).numpy(),
         velvet.stream_sample_rate, subtype="PCM_16")
Path("ref-en.txt").write_text(ingles + "\n", encoding="utf-8")
```

Gere a primeira frase no diretório de trabalho que contém os pesos. O comando lê texto UTF-8 de stdin e grava um WAV PCM16 a 24 kHz.

```bash
build/omnivoice-tts --model omnivoice-base-Q8_0.gguf \
  --codec omnivoice-tokenizer-Q8_0.gguf --lang Portuguese --num-step 16 --seed 42 \
  --ref-wav ponte-referencia-en.wav --ref-text ref-en.txt --format wav16 \
  -o ponte-pt-01.wav <<'TEXTO'
João, feche a porta. A poção azul está sobre a mesa.
TEXTO
```

Cada frase inicia um novo processo de OmniVoice. O tempo de parede inclui a inicialização, a leitura dos pesos, a codificação do WAV de referência e a gravação da saída. O cache do sistema operacional pode reaproveitar páginas dos pesos entre processos. Este teste exercita o modo de saída para arquivo. A primeira amostra PCM que um cliente escutaria em streaming requer outra medição. [Métricas e textos](ponte-metricas.json)
