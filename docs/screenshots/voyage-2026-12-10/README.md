# Uma partida do Sertão das Sete Luas

Os vídeos acompanham a entrada no mundo, a retomada da campanha, a conversa com o Coronel Aristeu, a inspeção da Fazenda Lobo no mapa e a leitura da cena. A campanha, a conta e os personagens usados na demonstração são de teste. O backend da VM serviu a história e a arte. O Chromium usou uma janela de desktop de 1440 × 900 e uma janela móvel de 390 × 844.

| Percurso | Desktop | Celular emulado |
|---|---|---|
| Vídeo | [Assistir](desktop-movie.mp4) | [Assistir](mobile-movie.mp4) |
| Biblioteca | [Abrir imagem](desktop-home.png) | [Abrir imagem](mobile-home.png) |
| Seleção do modo | [Abrir imagem](desktop-inicio.png) | [Abrir imagem](mobile-inicio.png) |
| Confirmação do personagem e do começo | [Abrir imagem](desktop-pronto.png) | [Abrir imagem](mobile-pronto.png) |
| Partida | [Abrir imagem](desktop-partida.png) | [Abrir imagem](mobile-partida.png) |
| Conversa pelo retrato | [Abrir imagem](desktop-conversa.png) | [Abrir imagem](mobile-conversa.png) |
| Inspeção de um lugar | [Abrir imagem](desktop-mapa.png) | [Abrir imagem](mobile-mapa.png) |
| Leitura cinematográfica | [Abrir imagem](desktop-cena.png) | [Abrir imagem](mobile-cena.png) |
| Trilha durante a cena | [Abrir imagem](desktop-trilha.png) | [Abrir imagem](mobile-trilha.png) |

## O que foi exercitado

- Uma campanha solo rodou com a saída para a internet bloqueada. O modelo da VM narrou o turno, o OmniVoice sintetizou a fala e o ComfyUI gerou uma imagem de 1024 × 768. O chat do NPC preservou o número do turno. [Tempos por etapa e migração de 22 memórias](../../vm_runbooks/2026-12-10-autonomia.md)
- Na mesa cooperativa, duas contas entraram por convite e enviaram uma intenção cada. A resolução gerou uma narração para ambas em 12,3 s pelo modelo da VM. O chat da mesa ficou fora do histórico de ações.
- A cópia de uma campanha teve sua própria viagem. A original continuou em Pedra Furada. Pelo navegador móvel, o pacote exportado foi restaurado com dez fichas, três memórias de NPC, uma imagem e três ações.
- O Studio importou um arquivo de mundo com personagens homônimos. A prévia expõe as perdas de conversão. A cópia local conserva o identificador de origem de cada ficha. [Cobertura do formato](../../paridade-voyage/studio.md)
- A fala da Guardiã foi sintetizada com o mesmo texto e duas referências. A comparação de sotaque ainda depende de escuta. [Ouvir os pares](../../pesquisas/2026-12-09-voz-e-video/testes-pt/sotaque/partida-2026-12-10/README.md)

Na revisão de código usada para publicar essas telas, a suíte do backend passou com 2.444 testes e seis pulados. Houve avisos de depreciação e um aviso de uma tarefa de imagem ainda em execução ao encerrar um banco de teste. A suíte da interface passou com 184 testes. As duas gravações confirmam o estado de reprodução da trilha pela saída de áudio do navegador.

As capturas demonstram o nosso jogo. A comparação com o Voyage distingue a interface pública observada, os recursos documentados pela Latitude e as funções verificadas no projeto. [Pesquisa e fontes](../../paridade-voyage/README.md)
