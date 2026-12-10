# Trilha musical local — primeira versão

Esta é a primeira versão jogável da trilha. Ela toca só no navegador do jogador, sem rede, sem chave e sem usar a GPU da VM.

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

Não houve mudança no schema, no backend, no Modal nem na Home. Nenhuma dependência nova foi adicionada.

## Limites desta versão

- **A trilha não é portátil.** A preferência e o arquivo ficam só neste navegador. Eles não entram no save, no pacote `.aidl.zip`, na duplicação de aventura nem chegam aos outros jogadores da mesa. O painel diz isso ao lado do botão do arquivo. Em aba anônima ou com a cota cheia, o arquivo vale só até fechar a cena, e o painel avisa.
- A trilha só existe na cena e no replay (`/adventures/:id/novel` e a camada da cena sobre o Play). Ela não toca na tela principal do Play.
- Os temas são fixos e não mudam com o clima da cena nem com o local do mapa. Também não há transição cruzada entre temas.
- Há um arquivo por campanha, sem playlist.
- Mundos, mods, pacotes e comunidade não declaram trilha. A API de pacotes e mods não foi estendida.
- O abaixamento depende do player PCM avisar o fim da voz. Se uma voz nunca terminar nem for parada, a música continua baixa até sair da cena. Áudios tocados por `new Audio()` (prévia de voz nas Configurações e na clonagem) não abaixam a trilha.
- Não há mixagem, geração por modelo nem exportação de música.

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
