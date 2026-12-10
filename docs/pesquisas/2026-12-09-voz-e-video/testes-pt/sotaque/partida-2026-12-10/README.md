# Guardiã da Ponte durante a partida (10/12/2026)

A pergunta era se a voz desenhada no Velvet chega ao jogador durante a partida, pelo mesmo caminho que o jogo usa para a fala de um NPC. Chega: o NPC fala com a voz que o jogador escolheu no card, sem mudar o narrador de ninguém.

## O caminho testado

1. **Velvet.** A voz foi desenhada por descrição no VelvetVoice Mini. O resultado é o WAV inglês `ponte-referencia-en.wav` (SHA-256 `ea4149dd…`). [Origem, créditos e como reproduzir](../../ponte-reproducao.md)
2. **Referência brasileira.** A frase em português veio do Pocket TTS (preset Rafael) e recebeu o timbre do Velvet pelo OpenVoice V2. O resultado é `guardia-referencia-br.wav` (SHA-256 `2b788060…`). [Preparo](../README.md#preparação-da-nova-referência)
3. **Cadastro.** As duas referências foram cadastradas pelo jogo no staging, por `POST /voices/clone` com transcrição. O SHA-256 foi conferido antes do envio.
4. **Escolha na partida.** A voz PT-BR foi posta no card da *Fada dos Espelhos*, que é fictícia, na aventura sintética de staging. A escolha usa `PATCH /adventures/…/cards/…`, a mesma que o jogador faz na aba de NPCs.
5. **Plano de fala.** `POST /tts/plan` recebeu um turno com a fala da Fada numa linha de travessão. O plano separou três trechos. Os dois de narração ficaram com o narrador (`voice: null`). A fala da Fada saiu com o clone, `card_id` da Fada e emoção `joy`.
6. **Áudio.** `POST /tts/stream` tocou o trecho da Fada no OmniVoice real da VM. Ele roda como `omnivoice-serve` residente, no servidor de voz ABZ :8001, com a L4, o modelo Q8 e 16 passos.

Ouça o resultado no jogo em [partida-fada-02.wav](partida-fada-02.wav).

## A/B com o mesmo texto

As duas versões usam o mesmo OmniVoice e o mesmo texto. **A** usa a referência inglesa do Velvet, que é a base atual da voz. **B** usa a referência brasileira.

| Texto | A · ref. EN (Velvet) | B · ref. PT-BR |
|---|---|---|
| Boa noite, tia. Hoje é dia de festa: tem cuscuz, tapioca e muita gente cantando. | [ab-1-en.wav](ab-1-en.wav) · 5,62 s | [ab-1-br.wav](ab-1-br.wav) · 5,13 s |
| Ô, menino, cê não viu a ponte? Tá logo ali, depois do coqueiro, pertinho da feira. | [ab-2-en.wav](ab-2-en.wav) · 5,28 s | [ab-2-br.wav](ab-2-br.wav) · 4,58 s |

As frases foram escolhidas para expor traços do sotaque brasileiro:

- “noite”, “tia”, “dia” e “gente” testam o *t* e o *d* chiados;
- “cantando” e “não” testam as vogais nasais;
- “cê” e “tá” testam a fala reduzida.

**Quem decide é a escuta.** O Whisper recuperou todas as palavras nas cinco gravações. Na B2, ele escreveu “você” onde foi dito “cê”, o que pode indicar uma pronúncia menos reduzida. Isso não decide o sotaque. Nesta sessão não houve escuta humana, então a escolha entre A e B continua aberta.

Tempos em `/tts/stream`, uma requisição por vez:

| Gravação | Até 100 ms de áudio | Total |
|---|---|---|
| A1 | 3,07 s | 3,08 s |
| B1 | 3,70 s | 3,70 s |
| A2 | 1,84 s | 3,99 s |
| B2 | 2,04 s | 4,74 s |
| Fada na partida | 3,65 s | 3,66 s |

Frases de até 80 caracteres saem num bloco só, por isso o primeiro áudio quase coincide com o total. Todos os números estão em [medidas.json](medidas.json), e a sonda está em [guardia_partida.py](guardia_partida.py).

## Cuidados e limites

- **Sem disputar com jogadores.** Antes de cada pedido, a sonda lia o log do nginx de produção e esperava se houvesse voz ou turno nos últimos 3 minutos. Não havia: o último uso de voz em produção foi às 14:42, e não havia jobs nem fila no ComfyUI. Foram 23 chamadas ao servidor de voz, em série: 2 cadastros e 5 sínteses na rodada final, 2 cadastros e 4 sínteses numa rodada anterior descartada, e 10 transcrições de controle (cada gravação foi transcrita duas vezes por engano).
- **Nada mudou para os outros.** Os clones temporários foram apagados do staging, e o card da Fada voltou a ficar sem voz. Narrador, padrão de voz e configurações de produção ficaram iguais. Nada foi baixado.
- **Vozes de pessoas reais ficaram de fora.** Os narradores configurados nos dois ambientes usam outras referências. Por isso, nenhum trecho de narrador foi sintetizado, e o padrão do narrador não serve como “base” neste A/B.
- **Emoção.** No jogo, o `FeedItem` manda a emoção do plano, que aqui era `joy`. A sonda pediu o áudio sem emoção, e o servidor usou `neutral`. O cadastro e o uso do clone não mudam, mas o tom pode diferir um pouco do que o jogador ouviria.
- **Travessão no meio do parágrafo.** O plano só separa falas de travessão que começam uma linha, ou falas entre aspas. Na primeira rodada, a fala estava no meio do parágrafo (`… brilha. — Boa noite… — diz a Fada`) e ficou inteira com o narrador. É uma limitação já existente no `voice_plan.py`, e não foi corrigida aqui.
- **Quem pode usar a voz.** O jogo não impede o uso, mas cada clone pertence a uma conta:
  - o dono do clone pode usá-lo em qualquer aventura;
  - os outros jogadores só o usam nas aventuras desse dono.

  Outro jogador pode cadastrar a mesma referência na própria conta pela janela de clonagem, já que os dois WAVs e as transcrições estão neste repositório. Ninguém precisou mudar o padrão de voz. Em produção, as duas vozes da Guardiã já estão na biblioteca da conta do dono.
- **Licença.** As referências vocais do Velvet são de LAION/TTS-AGI, sob CC BY 4.0. Os pesos do Velvet também são CC BY 4.0. O OpenVoice V2 é da MyShell. O GGUF do OmniVoice é CC BY-NC 4.0, o que impede uso comercial.
