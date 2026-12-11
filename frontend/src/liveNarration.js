// Narração ao vivo: a voz começa enquanto o narrador ainda escreve.
//
// Os tokens chegam pelo stream do turno; a cada frase completa (a primeira
// curta, para a voz sair logo) o pedaço vai para o plano de vozes e para o
// TTS. O áudio é pedido em sequência, sem esperar a reprodução, e toca na
// ordem: o servidor de voz gera um trecho por vez e fica à frente do que toca.

import { api } from './api.js'
import { createPcmPlayer, readAhead, readPcm16Wav } from './pcmStream.js'
import { emotionForLine } from './ttsText.js'
import { speakNarration, stopNarration } from './components/avatar/avatarBus.js'

export const FIRST_PIECE_MIN = 40
// O primeiro pedaço pode parar numa vírgula: a voz começa sem esperar uma
// frase longa terminar.
const FIRST_CLAUSE_MIN = 50
export const PIECE_MIN = 120
// Frase sem pontuação por muito tempo: corta no último espaço.
const PIECE_MAX = 400
export const STOP_EVENT = 'aidl:stop-live-narration'
// { actionId, active }: o botão de narrar da ação mostra "Parar" enquanto a
// voz ao vivo dela toca.
export const LIVE_EVENT = 'aidl:live-narration'

// A ação cuja voz ao vivo está tocando. O item da ação pode ser recriado
// (a lista recarrega no fim do turno) e pergunta isto ao montar.
let liveAction = null

export function currentLiveAction() {
  return liveAction
}

export function markLiveAction(actionId, active) {
  if (active) liveAction = actionId
  else if (String(liveAction) === String(actionId)) liveAction = null
  else return
  window.dispatchEvent(new CustomEvent(LIVE_EVENT, { detail: { actionId, active } }))
}

function quotesOpen(text) {
  const count = (ch) => text.split(ch).length - 1
  return count('"') % 2 === 1 || count('“') > count('”') || count('«') > count('»')
}

// Próximo pedaço pronto a partir de `start`: termina numa frase completa (ou
// fim de linha), com pelo menos `min` caracteres. Não corta com aspas abertas
// nem logo depois delas: "…", disse Marina — quem fala vem depois da fala.
// null se ainda não há pedaço pronto.
export function takeReady(text, start, min, { clause = false } = {}) {
  const ends = clause ? /[.!?…,;:](?=\s)|\n/g : /[.!?…](?=\s)|\n/g
  ends.lastIndex = start
  let match
  while ((match = ends.exec(text))) {
    const cut = match.index + 1
    const isClause = /[,;:]/.test(match[0])
    if (cut - start < (isClause ? Math.max(min, FIRST_CLAUSE_MIN) : min)) continue
    if (quotesOpen(text.slice(0, cut))) continue
    const piece = text.slice(start, cut).trim()
    if (piece) return { piece, next: cut }
  }
  if (text.length - start > PIECE_MAX && !quotesOpen(text)) {
    const space = text.lastIndexOf(' ', text.length - 1)
    if (space > start) return { piece: text.slice(start, space).trim(), next: space }
  }
  return null
}

export function createLiveNarrator({ adventureId, onError } = {}) {
  const controller = new AbortController()
  const { signal } = controller
  let text = ''
  let cursor = 0
  let pieces = 0
  let stopped = false
  let played = false
  let useAvatar = null
  let player = null
  let genChain = Promise.resolve()
  let playChain = Promise.resolve()
  let markDone
  const done = new Promise((resolve) => { markDone = resolve })

  const fail = (err) => {
    if (stopped || err?.name === 'AbortError') return
    stop()
    onError?.(err)
  }

  const play = async ({ part, response }) => {
    if (stopped) return
    if (useAvatar !== false) {
      const playback = speakNarration({ response, signal, text: part.text, interrupt: !played, speed: part.speed })
      played = true
      if (playback) {
        useAvatar = true
        await playback
        return
      }
      useAvatar = false
    }
    played = true
    let ended
    const done = new Promise((resolve) => { ended = resolve })
    const current = createPcmPlayer({ onEnded: ended, speed: part.speed })
    player = current
    await readPcm16Wav(response, {
      onFormat: (fmt) => current.start(fmt.sampleRate),
      onSamples: (pcm) => current.write(pcm),
    })
    current.finish()
    await done
    if (player === current) player = null
  }

  const enqueue = (pieceText) => {
    genChain = genChain.then(async () => {
      if (stopped) return
      let segments = [{ text: pieceText, voice: null, emotion: null }]
      try {
        const plan = await api.voice.plan(pieceText, adventureId, { signal })
        if (Array.isArray(plan?.segments) && plan.segments.length) segments = plan.segments
      } catch (err) {
        if (err?.name === 'AbortError') throw err
      }
      for (const segment of segments) {
        if (stopped) return
        const part = {
          text: segment.text,
          voice: segment.voice || null,
          emotion: segment.emotion || emotionForLine(segment.text),
          // Velocidade da voz do mundo deste NPC; o narrador fala em 1.
          speed: segment.voice ? segment.speed || 1 : 1,
        }
        // Toca enquanto chega; o próximo pedido sai quando este acabou de
        // chegar, e o servidor de voz nunca fica com mais de um na fila.
        const response = readAhead(await api.voice.ttsStream(part.text, part.voice, {
          emotion: part.emotion, adventureId, signal,
        }))
        playChain = playChain.then(() => play({ part, response })).catch(fail)
        await response.finished
      }
    }).catch(fail)
  }

  const drain = () => {
    for (;;) {
      const ready = pieces === 0
        ? takeReady(text, cursor, FIRST_PIECE_MIN, { clause: true })
        : takeReady(text, cursor, PIECE_MIN)
      if (!ready) return
      cursor = ready.next
      pieces += 1
      enqueue(ready.piece)
    }
  }

  const onStop = () => stop()
  window.addEventListener(STOP_EVENT, onStop)

  function stop() {
    if (stopped) return
    stopped = true
    window.removeEventListener(STOP_EVENT, onStop)
    controller.abort()
    player?.stop()
    if (useAvatar) stopNarration()
    markDone()
  }

  return {
    push(token) {
      if (stopped || !token) return
      text += token
      drain()
    },
    // Fim do turno: fala o que sobrou. true se algo foi (ou vai ser) narrado.
    finish() {
      if (stopped) return pieces > 0
      drain()
      const rest = text.slice(cursor).trim()
      cursor = text.length
      if (rest) {
        pieces += 1
        enqueue(rest)
      }
      // Solta o ouvinte quando o último pedaço terminar de tocar.
      genChain.then(() => playChain).finally(() => {
        if (!stopped) window.removeEventListener(STOP_EVENT, onStop)
        markDone()
      })
      return pieces > 0
    },
    stop,
    // Resolve quando a última fala termina ou a narração para.
    done,
    get active() {
      return !stopped && pieces > 0
    },
  }
}
