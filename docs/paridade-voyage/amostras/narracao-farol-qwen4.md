# Narração local: o farol da ilha

Gerada em 10/12/2026, às 16h16, pelo narrador local da VM. Foi uma única chamada direta a `POST http://127.0.0.1:1234/v1/chat/completions`, sem passar pelo jogo, e nenhum serviço externo foi usado.

- **Modelo:** `OpenUncensored_Qwen4-35B-A3B-Uncensored-IQ4_XS.gguf`, no llama.cpp `b12994` com `-cmoe --moe-cache-mib 3072` e 5 slots, todos ociosos antes da chamada.
- **Parâmetros:** `temperature` 0,85, `min_p` 0,08, `top_p` 1,0, `max_tokens` 360, `seed` 4242 e `enable_thinking: false`, a mesma regra do jogo para modelos Qwen híbridos.
- **Tempo:** 172 tokens de prompt em 1.27 s e 345 tokens gerados em 8.19 s (42.0 tok/s). O total foi 9.47 s e a geração terminou com `finish_reason=stop`.

## Prompt

**Sistema:** Você é o narrador de uma aventura de fantasia em português do Brasil. Escreva em segunda pessoa, prosa viva, 2 parágrafos curtos, sem listas, sem rótulos, terminando em um momento de decisão. Inclua uma única fala curta de um personagem, entre aspas.

**Usuário:** Cenário: um farol abandonado numa ilha de pedra, fim da tarde, maré subindo. Personagem do jogador: Iara, cartógrafa. NPC: Tomé, velho faroleiro, desconfiado mas faminto. Ação do jogador: Iara oferece metade do pão a Tomé e pergunta por que a lanterna do farol está apagada.

## Saída, sem edição

A maré sobe com um cheiro de ferro e algas mortas, lambendo as pedras negras que cercam a ilha como dentes gastues. Iara sente o peso do mapa enrolado na lateral da bolsa — pergaminhos cheios de rotas que nunca existiram, costeiros inventados a partir de boatos de taverna. O farol se ergue acima dela, torre de pedra rachada, e na sua base um homem a observa com olhos fundos que não piscam. Ela para, puxa a faca, corta o pão ao meio. A crosta estala no silêncio. Estende metade sem dizer nada, e o velho Tomé aceita com dedos que tremem mais de fome do que de idade.

Tomé come devagar, os olhos sem sair dos dela, e só então fala — a voz arrastada como âncora em areia: *"Quem sobe essa ilha nunca desce pela mesma."* Iara ergue o queixo para a lanterna apagada, o vidro escuro e cego no topo da torre, e pergunta por que a chama dorme. Ele para de mastigar. Olha para o mar, depois para ela, e engole. A maré já cobre as pedras por onde ela chegou; não há mais volta antes da escuridão. Ela pode exigir resposta ali na base gelada, ou subir a escada em espiral que range dentro do farol e descobrir o que Tomé guarda no topo — mas cada degrau a aproxima de uma verdade que talvez queira mapear, ou talvez preferisse deixar fora de qualquer mapa que já tenha feito.

## Leitura

- **Acertos:** o português é fluente, o modelo seguiu o cenário e a ação (dividir o pão e perguntar pela lanterna), escreveu uma fala curta do NPC e terminou com uma escolha.
- **Falhas:** a narração saiu em terceira pessoa, embora o prompt pedisse a segunda. Há um não-vocábulo ("gastues") e um termo deslocado ("costeiros inventados").
- **Alcance:** é uma amostra só. Ela prova que o narrador local responde em português. Não mede a qualidade média.
