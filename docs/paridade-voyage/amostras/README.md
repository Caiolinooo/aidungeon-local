# Amostras originais da geração local

Geradas em 10 de dezembro de 2026, entre 16h16 e 16h18 (horário de Brasília), na VM do jogo (NVIDIA L4 de 24 GB). Nenhum provedor pago ou externo foi chamado e nenhuma chave da Voyage foi usada. O texto é fictício e foi escrito para este ensaio. A amostra não contém dados de jogadores.

| Arquivo | O que é | Motor | Medição |
|---|---|---|---|
| [narracao-farol-qwen4.md](narracao-farol-qwen4.md) | Turno de aventura em português, 345 tokens | Qwen4-35B-A3B Uncensored IQ4_XS no `llama-server` local (porta 1234) | 9,47 s no total, 42,0 tok/s de geração, 135 tok/s de prompt |
| [fala-tome-omnivoice-m1.wav](fala-tome-omnivoice-m1.wav) | Fala curta do NPC Tomé, 5,83 s, WAV PCM16 mono a 24 kHz | OmniVoice Q8 residente (`omnivoice-serve`), voz M1, emoção `fear`, pela rota do jogo `/api/tts/stream` do staging | Primeiro áudio em 1,58 s, resposta completa em 2,93 s |

O Whisper large-v3-turbo da própria VM transcreveu o WAV como *"Quem sobe esta ilha nunca desce pelo mesmo caminho. Feche a porta, Yara. A maré já chegou."* O roteiro era *"Quem sobe esta ilha nunca desce pelo mesmo caminho. Feche a porta, Iara: a maré já chegou."* A única diferença é a grafia "Yara", que soa igual.

O jogo entrega um WAV progressivo, cujo cabeçalho deixa a duração em aberto. Para reprodução e busca neste arquivo, fechamos os dois campos de tamanho do WAV, preservando integralmente o áudio PCM. SHA-256 do arquivo reproduzível: `32ec896d5e87705bbcf9bf3cbe2888a506a34f0e66b2e215d219cd8d7054f2cc`. SHA-256 da resposta progressiva original: `be0f91177cb37b62a9aadd550e7bb2f7b2089c5933b21e233203fa7960ca6bb8`.

## Limites

- Há uma amostra de cada tipo, com uma semente e um texto. Ela mostra que a geração local funciona, mas não mede a qualidade média do narrador.
- O texto contém um erro do modelo ("gastues") e uma palavra fora de contexto ("costeiros"). O prompt pedia segunda pessoa, e o modelo escreveu em terceira.
- O modelo de voz e a voz têm limites de licença.
  - Os pesos GGUF do OmniVoice declaram CC BY-NC 4.0, que proíbe uso comercial.
  - A referência da voz fixa M1 vem do servidor de voz ABZ. Este repositório não registra a origem dela.
  - Para distribuir o jogo, use uma voz de origem documentada, como a sintética *Velvet — Guardiã da Ponte* ([reprodução](../../pesquisas/2026-12-09-voz-e-video/testes-pt/ponte-reproducao.md)).
- Nenhuma imagem nova foi gerada. O motivo e o ensaio anterior estão em [geracao-local.md](../geracao-local.md#imagem).
