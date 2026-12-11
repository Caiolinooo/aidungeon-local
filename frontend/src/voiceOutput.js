// Como este jogador ouve a voz: velocidade (0,5× a 2×) e volume (0 a 150%).
// Vale para todo áudio de fala: narração ao vivo, o botão "Ouvir" de cada
// turno, a fala dos personagens na cena e a prévia de voz dos NPCs.
//
// O valor fica gravado no servidor, por usuário (/settings/voice/me). Uma
// cópia local faz a preferência valer já na primeira fala, antes da resposta
// do servidor. O tocador PCM lê daqui (ver pcmStream.js).

import { clampSpeed, combineSpeed, SPEED_MAX, SPEED_MIN } from './timeStretch.js'

export { SPEED_MAX, SPEED_MIN }
export const VOLUME_MIN = 0
export const VOLUME_MAX = 1.5
export const VOICE_OUTPUT_DEFAULT = Object.freeze({ speed: 1, volume: 1 })
const KEY = 'aidl:voice-output'

export function clampVolume(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return 1
  return Math.min(VOLUME_MAX, Math.max(VOLUME_MIN, n))
}

export function normalizeVoiceOutput(value) {
  const raw = value && typeof value === 'object' ? value : {}
  return {
    speed: Math.round(clampSpeed(raw.speed ?? raw.voice_speed ?? 1) * 100) / 100,
    volume: Math.round(clampVolume(raw.volume ?? raw.voice_volume ?? 1) * 100) / 100,
  }
}

function storage() {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

function readLocal() {
  try {
    return normalizeVoiceOutput(JSON.parse(storage()?.getItem(KEY) || 'null'))
  } catch {
    return { ...VOICE_OUTPUT_DEFAULT }
  }
}

let current = readLocal()
const listeners = new Set()

export function getVoiceOutput() {
  return current
}

// Aplica já (e avisa quem está tocando). Não grava no servidor.
export function setVoiceOutput(patch) {
  const next = normalizeVoiceOutput({ ...current, ...(patch || {}) })
  if (next.speed === current.speed && next.volume === current.volume) return current
  current = next
  try { storage()?.setItem(KEY, JSON.stringify(next)) } catch { /* sem armazenamento */ }
  for (const fn of [...listeners]) {
    try { fn(next) } catch { /* ouvinte */ }
  }
  return next
}

export function onVoiceOutput(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

// Volta ao padrão sem soltar os ouvintes (o tocador PCM se inscreve ao carregar).
export function resetVoiceOutputForTests() {
  current = { ...VOICE_OUTPUT_DEFAULT }
  loaded = null
}

// Corpo do PUT /settings/voice/me.
export function voiceOutputBody(value) {
  const { speed, volume } = normalizeVoiceOutput(value)
  return { voice_speed: speed, voice_volume: volume }
}

let loaded = null

// Busca a preferência gravada, uma vez por sessão da página. Só com login e
// no navegador; falha de rede fica com a cópia local.
export function ensureVoiceOutputLoaded() {
  if (loaded) return loaded
  if (typeof document === 'undefined' || typeof fetch !== 'function') return Promise.resolve(current)
  loaded = (async () => {
    try {
      const [{ getToken }, { fetchVoiceOutput }] = await Promise.all([
        import('./auth.js'), import('./api/voiceOutput.js'),
      ])
      if (!getToken()) {
        loaded = null
        return current
      }
      return setVoiceOutput(await fetchVoiceOutput())
    } catch {
      loaded = null
      return current
    }
  })()
  return loaded
}

// <audio> comum (prévia de voz em MP3): o navegador já mantém o tom.
// voiceSpeed: velocidade própria da voz (voz do mundo), vezes a de quem ouve.
export function applyVoiceOutput(audio, voiceSpeed = 1) {
  if (!audio) return audio
  const { speed, volume } = current
  try {
    audio.preservesPitch = true
    audio.mozPreservesPitch = true
    audio.webkitPreservesPitch = true
    audio.playbackRate = combineSpeed(speed, voiceSpeed)
    audio.volume = Math.min(1, volume)
  } catch { /* elemento sem suporte */ }
  return audio
}

export function speedLabel(value) {
  const speed = normalizeVoiceOutput({ speed: value }).speed
  return `${String(speed).replace('.', ',')}×`
}

export function volumeLabel(value) {
  return `${Math.round(normalizeVoiceOutput({ volume: value }).volume * 100)}%`
}
