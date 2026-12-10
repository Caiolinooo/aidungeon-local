# Guardiã da Ponte em português brasileiro

As duas gravações abaixo usam o mesmo texto e o mesmo OmniVoice da VM. Ouça as vogais nasais em “amanhã”, “põe” e “pão” e o ritmo de “vem conversar com a gente”. O Whisper recuperou todas as palavras nas duas gravações. A escuta é o critério para decidir qual delas soa brasileira e preserva o timbre desejado.

| Frase | Referência do Velvet em inglês | Referência em português brasileiro |
|---|---|---|
| Amanhã de manhã, põe o pão de queijo na mesa e vem conversar com a gente. | [Ouvir original](guardia-original-2.wav) | [Ouvir teste PT-BR](guardia-br-2.wav) |
| A névoa cobriu a ponte. João, traga a lanterna e siga a minha voz. | [Ouvir original](guardia-original-1.wav) | [Ouvir teste PT-BR](guardia-br-1.wav) |

Na versão brasileira da segunda linha, o Whisper transcreveu “siga minha voz” e omitiu o artigo “a”. O serviço já selecionava o idioma Portuguese nos dois testes. Na biblioteca de vozes da conta, as opções se chamam **Velvet — Guardiã da Ponte** e **Guardiã da Ponte · teste PT-BR**.

## Preparação da nova referência

1. A entonação de partida vem das frases 1 e 3 sintetizadas pelo Pocket TTS português de 24 camadas com o preset brasileiro Rafael, separadas por 200 ms de silêncio. [Medições e origem da voz](../pocket-24l-medidas.json)
2. O conversor de timbre OpenVoice V2 recebeu a fala em português como fonte e o áudio inglês produzido pelo Velvet como alvo de timbre. Usei a CPU, semente 42, duas threads, `tau=0.3` e o conversor oficial da revisão `f36e7ed`. A referência resultante tem 8,20 s a 22,05 kHz. O Whisper recuperou sua transcrição integral. [Conversor da MyShell](https://huggingface.co/myshell-ai/OpenVoiceV2/tree/f36e7edfe1684461a8343844af60babc2efbb727/converter) · [Referência em português](guardia-referencia-br.wav) · [Origem e créditos da Guardiã](../ponte-reproducao.md)
3. O jogo cadastrou o WAV e sua transcrição em português. A L4 rodou OmniVoice para as quatro falas. A primeira gravação original já estava no cache, por isso seu tempo de resposta não serve para comparação de desempenho. [Roteiros, resultados e identificação dos testes](sotaque.json)

## Durante a partida

Em 10/12/2026, a mesma voz foi testada pelo caminho do jogo. Ela foi escolhida no card de um NPC fictício e passou pelo plano de fala e pelo OmniVoice da VM. O teste inclui um novo A/B com frases que expõem o sotaque. [Registro e amostras](partida-2026-12-10/README.md)
