// Ditado ao vivo: texto parcial enquanto a pessoa fala e parada sozinha no
// silêncio. O servidor de voz usa o Whisper large-v3-turbo (17 s de áudio em
// menos de 1 s), então retranscrever o áudio acumulado a cada ~1,2 s é barato.

import { api } from './api.js'

export const PARTIAL_EVERY_MS = 1200
const SPEECH_RMS = 0.015
export const SILENCE_STOP_MS = 1600
const MAX_RECORD_MS = 60000

// true quando já houve fala e o silêncio depois dela passou do limite.
export function silenceReached({ heardSpeech, lastLoudAt, now, silenceMs = SILENCE_STOP_MS }) {
  return Boolean(heardSpeech) && now - lastLoudAt >= silenceMs
}

export function rms(samples) {
  let sum = 0
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]
  return samples.length ? Math.sqrt(sum / samples.length) : 0
}

// Liga o texto parcial e a parada no silêncio de uma gravação em curso.
// getChunks() devolve os pedaços do MediaRecorder até agora; onPartial(text)
// recebe cada parcial; onSilence() é chamado uma vez para parar a gravação.
// Devolve a função que desliga tudo.
export function startLiveDictation({ stream, getChunks, mimeType, onPartial, onSilence }) {
  const controller = new AbortController()
  let busy = false
  let done = false
  const started = Date.now()

  const timer = setInterval(() => {
    if (busy || done) return
    const chunks = getChunks()
    if (!chunks.length) return
    const blob = new Blob(chunks, { type: mimeType || 'audio/webm' })
    if (blob.size < 2000) return
    busy = true
    api.voice.stt(blob, { signal: controller.signal })
      .then(({ text }) => {
        const t = (text || '').trim()
        if (!done && t) onPartial(t)
      })
      .catch(() => { /* parcial falhou: o final ainda vem no stop */ })
      .finally(() => { busy = false })
  }, PARTIAL_EVERY_MS)

  let ctx = null
  let poll = null
  try {
    const Ctx = globalThis.AudioContext || globalThis.webkitAudioContext
    ctx = new Ctx()
    const analyser = ctx.createAnalyser()
    analyser.fftSize = 2048
    ctx.createMediaStreamSource(stream).connect(analyser)
    const buf = new Float32Array(analyser.fftSize)
    let heardSpeech = false
    let lastLoudAt = Date.now()
    poll = setInterval(() => {
      if (done) return
      analyser.getFloatTimeDomainData(buf)
      const now = Date.now()
      if (rms(buf) >= SPEECH_RMS) {
        heardSpeech = true
        lastLoudAt = now
      }
      if (silenceReached({ heardSpeech, lastLoudAt, now }) || now - started > MAX_RECORD_MS) {
        stop()
        onSilence()
      }
    }, 100)
  } catch {
    /* sem Web Audio: sem parada automática, o botão continua parando */
  }

  function stop() {
    if (done) return
    done = true
    clearInterval(timer)
    if (poll) clearInterval(poll)
    controller.abort()
    try { ctx?.close() } catch { /* contexto já fechado */ }
  }
  return stop
}
