# Trilha musical

A trilha tem duas partes. A primeira versão toca só no navegador do jogador, sem rede, sem chave e sem usar a GPU da VM: temas embutidos e um arquivo do próprio jogador. A segunda guarda faixas no servidor, por mundo e por campanha, e troca de música sozinha conforme a cena. As duas convivem no mesmo botão **Trilha**.

## Biblioteca no servidor (segunda versão)

- **Faixas por mundo e por campanha.** O dono do cenário envia faixas no editor do mundo (seção *Trilha do mundo*); o dono da aventura envia as da campanha no botão **Trilha → Faixas da campanha**. O servidor confere pelo conteúdo que o arquivo é áudio (mp3, ogg, wav, m4a/aac, flac, webm) e recusa acima de 40 MB. Dá para ouvir, renomear, baixar e apagar cada faixa.
- **Uso de cada faixa.** Exploração, combate, cidade, tensão, criação de personagem ou um lugar pelo nome (`local:<nome>`). Em cada escopo um uso tem uma faixa só: escolher outra deixa a antiga guardada sem uso. A faixa da campanha vence a do mundo no mesmo uso.
- **O que toca agora.** `GET /api/adventures/{id}/soundtrack` devolve as faixas e `now`. A ordem é: faixa fixada por gatilho, combate (sem faixa de combate, a de tensão), faixa do lugar atual, criação de personagem, tipo do lugar (perigo vira tensão; povoado vira cidade), exploração e, por fim, o padrão do mundo.
- **JSON de mundo.** Chave `music: {default, character_creation, by_location: {lugar: faixa}}`. A faixa é o nome ou o id de uma faixa enviada, ou um tema embutido (`lareira`, `estrada`, `cripta`).
- **Gatilho.** Efeito `{"type": "music", "track": "<nome ou id>"}` fixa uma faixa até `{"type": "music", "clear": true}`. O turno em que o gatilho dispara leva `music` no resultado, e a faixa fixada fica no estado da aventura.
- **Troca automática.** A opção *Automática — segue a cena* relê `now` quando chega um evento do turno e a cada 30 segundos, e cruza as duas músicas em 1,6 s (cada fonte tem o próprio ganho; parar corta na hora). Sem faixa para a cena toca um tema embutido: o que o mundo declarou, depois o `sceneTheme` que quem monta o controle passar, depois o tema do uso. Campanha com faixas, em que o jogador ainda não escolheu nada, já abre em *Automática*, em silêncio até ligar.
- **Baixar.** Qualquer faixa sai pelo botão *Baixar*. Os temas embutidos são montados em WAV (PCM 16 bits, mono) no navegador.
- **Música gerada (opcional).** O admin grava o endereço de um modelo local em `PUT /api/settings/music {endpoint}`. Com ele, a biblioteca aceita uma descrição e um nome e cada resultado vira uma tomada guardada sem uso, que o dono escolhe para um uso como qualquer faixa. Sem endereço, nada muda e a tela explica como enviar arquivos. Contrato do modelo: `POST` com `{"prompt", "duration"}`; a resposta é o áudio ou `{"audio": "<base64>"}`.
- **Quem pode.** Ouve quem joga a aventura (ou uma aventura criada daquele mundo). Só o dono da aventura, o dono do cenário ou o admin envia, renomeia, escolhe uso e apaga.

| Arquivo | Papel |
|---|---|
| `backend/app/soundtrack.py` | Faixas (`soundtrack_tracks`), validação do áudio, chave `music`, efeito de gatilho e a escolha da faixa da cena (`pick` é pura). |
| `backend/app/music_gen.py` | Pedido `music` na fila de mídia; chama o modelo configurado e guarda a tomada. |
| `backend/app/routes/soundtrack.py` | Rotas de mundo, campanha, faixa e configuração. |
| `frontend/src/components/soundtrack/soundtrackAuto.js` | Escolha da música no navegador, nomes dos usos e ordem da lista. Lógica pura. |
| `frontend/src/components/soundtrack/soundtrackWav.js` | Tema embutido em WAV. |
| `frontend/src/components/soundtrack/SoundtrackLibrary.jsx` | Biblioteca: enviar, ouvir, renomear, uso, baixar, apagar, tomadas. |
| `frontend/src/components/ScenarioSoundtrack.jsx` | A biblioteca do mundo no editor de cenário. |

`SoundtrackControl` continua com `campaignId`; `sceneTheme` é opcional. As preferências antigas valem como estavam: `theme` ganhou os valores `auto` e `faixa:<id>`.

Testes: `tests/test_soundtrack.py` (biblioteca, permissões, faixa da cena, chave `music`, gatilho, resultado do turno e música gerada com modelo falso) e `frontend/tests/soundtrackAuto.test.js` (escolha, usos, WAV e cruzamento).

Limites: as faixas do servidor não entram no pacote `.aidl.zip` nem na duplicação da aventura; os arquivos de uma aventura ou cenário apagado ficam no disco; a publicação de um mundo não leva as faixas dele.

## Primeira versão: som no navegador

## O que entra

- Um botão **Trilha** na barra da cena e do replay (`VisualNovel.jsx`). Ele abre um painel com estas opções:
  - ligar ou desligar a trilha desta campanha;
  - volume de 0 a 100 %, numa curva quadrática para soar mais natural;
  - três temas originais compostos por regra no próprio navegador:
    - *Lareira da estalagem*: ré dórico, 84 bpm;
    - *Estrada ao amanhecer*: sol maior, 98 bpm;
    - *Cripta silenciosa*: lá eólio, 60 bpm;
  - um arquivo de música do próprio jogador (mp3, ogg, wav, m4a, flac e outros formatos, até 40 MB), que toca em laço.
- A trilha fica em silêncio até o jogador ligar. Antes disso, nenhum `AudioContext` é criado.
- O som para ao sair da cena, porque o contexto é fechado. Ele também pausa quando a aba fica escondida e volta quando ela aparece.
- Bloqueio de autoplay: o jogador pode entrar numa campanha que já tinha a trilha ligada, sem nenhum gesto desde que a página carregou. Nesse caso o navegador segura o som. O botão fica tracejado, o painel explica o motivo e o próximo toque ou tecla em qualquer lugar solta o som.
- A narração e a trilha tocam juntas. Enquanto qualquer voz PCM toca (narração ao vivo, botão narrar, retrato falando), a música cai para 30 % do volume e volta depois.

## Como funciona

| Arquivo | Papel |
|---|---|
| `frontend/src/components/soundtrack/soundtrackMusic.js` | Receitas dos temas, composição com semente fixa e síntese em JS puro: pad senoidal, baixo, corda Karplus-Strong, sino e eco circular. Gera um laço contínuo, porque as caudas voltam para o começo do buffer. |
| `frontend/src/components/soundtrack/soundtrackPlayer.js` | Liga a fonte ao ganho, ao analisador e à saída, num `AudioContext` próprio. Usa um `AudioBufferSourceNode` em laço para os temas e um `<audio>` com `MediaElementSource` para o arquivo do jogador; assim o volume funciona também no iOS. Cuida de bloqueio, pausa e descarte. |
| `frontend/src/components/soundtrack/soundtrackStore.js` | Preferência por campanha em `localStorage` (`aidl:trilha:v1:<id da aventura>`) e arquivo em IndexedDB (`aidl-trilha`). Valida o arquivo. |
| `frontend/src/components/soundtrack/SoundtrackControl.jsx` e `.css` | Botão e painel. No celular, o botão vira só ícone e o painel vira uma folha presa embaixo. Escape fecha só o painel, não a cena. |
| `frontend/src/pcmStream.js` | O único acréscimo fora da pasta: `VOICE_EVENT` / `voicesActive()`, que avisa quando há voz tocando. |
| `frontend/src/pages/VisualNovel.jsx` | Ponto de montagem: um import e `<SoundtrackControl campaignId={adventureId} />`. |

A primeira versão não mudou schema nem backend. Nenhuma dependência nova foi adicionada.

## Limites desta versão

- **A trilha não é portátil.** A preferência e o arquivo ficam só neste navegador. Eles não entram no save, no pacote `.aidl.zip`, na duplicação de aventura nem chegam aos outros jogadores da mesa. O painel diz isso ao lado do botão do arquivo. Em aba anônima ou com a cota cheia, o arquivo vale só até fechar a cena, e o painel avisa.
- A trilha só existe na cena e no replay (`/adventures/:id/novel` e a camada da cena sobre o Play). Ela não toca na tela principal do Play.
- O arquivo do jogador continua um por campanha e só neste navegador. As faixas do servidor ficam na biblioteca descrita acima.
- Mods, pacotes e comunidade não declaram trilha. A API de pacotes e mods não foi estendida.
- O abaixamento depende do player PCM avisar o fim da voz. Se uma voz nunca terminar nem for parada, a música continua baixa até sair da cena. Áudios tocados por `new Audio()` (prévia de voz nas Configurações e na clonagem) não abaixam a trilha.
- Não há mixagem.

## Testes

- `frontend/tests/soundtrack.test.js` roda em Node, sem rede, e cobre:
  - cada tema tem RMS acima de 0,05, pico de até 0,8, nenhum segundo mudo e nenhum NaN;
  - a emenda do laço não tem salto maior que o maior passo interno;
  - a taxa de cruzamentos por zero é tonal, não de ruído;
  - os temas são determinísticos e diferentes entre si;
  - as preferências começam em silêncio, são isoladas por campanha e resistem a valores estragados;
  - a validação do arquivo;
  - o player com Web Audio falso: nada é criado antes do play, laço, bloqueio seguido de gesto, pausa, arquivo, erro e falta de Web Audio;
  - o sinal de voz do `pcmStream`.
- `frontend/scripts/soundtrack_e2e.js` testa no Chrome headless com a rede desligada (`unshare -rn`) e a API simulada, em desktop 1280×800 e celular 412×840 com toque. Ele mede o som na saída real do `AnalyserNode` da trilha. Cobre: liga e toca, abaixa durante a voz e volta, volume 0 silencia, troca de tema, arquivo do jogador, aviso de não portabilidade, Escape, aba escondida, bloqueio de autoplay depois de recarregar, preferência e arquivo mantidos, outra campanha começa desligada, sair fecha o áudio, nenhum pedido externo.

```sh
cd frontend
npx vite build --outDir /caminho/dist
unshare -rn sh -c 'ip link set lo up && node scripts/soundtrack_e2e.js /caminho/dist /caminho/capturas'
```
