// Fala uma linha solta: a resposta de um NPC na conversa, um quadro da cena.
// Usa a voz dada (a do card) ou, sem ela, a do narrador; passa pelo mesmo
// tocador PCM da narração, então a velocidade e o volume do jogador valem.
// Uma fala por vez: falar de novo corta a anterior.

import { api } from './api.js'
import { createPcmPlayer, readAhead, readPcm16Wav } from './pcmStream.js'
import { emotionForLine, splitNarration } from './ttsText.js'
import { STOP_EVENT } from './liveNarration.js'

const PART_CHARS = 1200

// Texto que vale a pena falar: sem marcação de ação do jogador nem asteriscos.
export function speakableLine(text) {
  return String(text || '')
    .replace(/^\s*>\s*/gm, '')
    .replace(/[*_`]+/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

// Pedidos de síntese de uma linha, na ordem.
// speed: velocidade própria da voz (voz do mundo); o tocador multiplica pela
// preferência de quem ouve.
export function lineParts(text, voice = null, speed = 1) {
  const line = speakableLine(text)
  if (!line) return []
  return splitNarration(line, PART_CHARS).map((part) => ({
    text: part,
    voice: voice || null,
    emotion: emotionForLine(part),
    speed: Number(speed) > 0 ? Number(speed) : 1,
  }))
}

// onState('idle' | 'loading' | 'playing', key): key é o que o chamador passou
// em speak(), para a tela saber qual linha está falando.
export function createLineVoice({ adventureId = '', onState, onError, deps = {} } = {}) {
  const tts = deps.ttsStream || ((part, signal) => api.voice.ttsStream(part.text, part.voice, {
    emotion: part.emotion, adventureId, signal,
  }))
  const makePlayer = deps.createPlayer || createPcmPlayer
  const readWav = deps.readWav || readPcm16Wav
  const ahead = deps.readAhead || readAhead
  const planFor = deps.plan || ((text, signal) => api.voice.plan(text, adventureId, { signal }))
  let token = 0
  let controller = null
  let player = null
  let currentKey = null

  const emit = (state, key) => {
    try { onState?.(state, key) } catch { /* tela */ }
  }

  function stop() {
    token += 1
    controller?.abort()
    controller = null
    player?.stop()
    player = null
    if (currentKey !== null) {
      const key = currentKey
      currentKey = null
      emit('idle', key)
    }
  }

  async function playOne(response, mine, key, speed = 1) {
    let ended
    const done = new Promise((resolve) => { ended = resolve })
    const current = makePlayer({ onEnded: ended, speed })
    player = current
    let noted = false
    try {
      await readWav(response, {
        onFormat: (fmt) => current.start(fmt.sampleRate),
        onSamples: (pcm) => {
          if (!noted && mine()) {
            noted = true
            emit('playing', key)
          }
          current.write(pcm)
        },
      })
      if (!mine()) return
      current.finish()
      await done
    } finally {
      if (player === current) player = null
      if (!mine()) current.stop()
    }
  }

  // Resolve true quando a linha tocou até o fim; false se foi cortada, vazia
  // ou falhou (o erro vai para onError).
  // plan: pede ao servidor os trechos da narração (narrador + falas de NPC com
  // voz no card); sem plano, a linha inteira sai na voz dada. Também aceita uma
  // função (signal) → {segments}, para quem já sabe que trecho planejar.
  async function speak(text, { voice = null, key = text, plan = false, speed = 1 } = {}) {
    stop()
    let parts = lineParts(text, voice, speed)
    if (!parts.length) return false
    // A narração ao vivo do turno cede a vez.
    if (typeof window !== 'undefined' && typeof CustomEvent === 'function') {
      window.dispatchEvent(new CustomEvent(STOP_EVENT))
    }
    const id = ++token
    const mine = () => token === id
    const ctrl = new AbortController()
    controller = ctrl
    currentKey = key
    emit('loading', key)
    try {
      if (plan) {
        try {
          const planned = await (typeof plan === 'function'
            ? plan(ctrl.signal)
            : planFor(speakableLine(text), ctrl.signal))
          const segments = Array.isArray(planned?.segments) ? planned.segments : []
          const fromPlan = segments.flatMap((segment) => lineParts(
            segment?.text, segment?.voice || voice, segment?.voice ? segment?.speed : speed)
            .map((part) => ({ ...part, emotion: segment?.emotion || part.emotion })))
          if (fromPlan.length) parts = fromPlan
        } catch (err) {
          if (err?.name === 'AbortError') throw err
        }
        if (!mine()) return false
      }
      let next = tts(parts[0], ctrl.signal)
      for (let i = 0; i < parts.length; i++) {
        const response = await next
        if (!mine()) {
          try { await response?.body?.cancel() } catch { /* corpo já fechado */ }
          return false
        }
        // O pedaço seguinte já entra na fila enquanto este toca.
        next = i + 1 < parts.length ? tts(parts[i + 1], ctrl.signal).then(ahead) : null
        next?.catch(() => {})
        await playOne(response, mine, key, parts[i].speed)
        if (!mine()) return false
      }
      if (controller === ctrl) controller = null
      currentKey = null
      emit('idle', key)
      return true
    } catch (err) {
      if (!mine()) return false
      stop()
      if (err?.name !== 'AbortError') onError?.(err)
      return false
    }
  }

  return {
    speak,
    stop,
    get speaking() {
      return currentKey
    },
  }
}
