// Áudio de referência da voz clonada: no máximo ~12 s.
//
// O OmniVoice relê a referência inteira em cada passo de cada trecho falado:
// com 30 s de referência a narração sai ~3x mais lenta que com 6 s e não
// acompanha a reprodução. Cortar numa pausa, antes de transcrever, mantém o
// texto igual ao áudio.

export const REFERENCE_MAX_S = 12
const CUT_FROM_S = 7
const RATE = 24000
const FRAME_S = 0.02

// Índice da amostra onde cortar: o trecho de 20 ms mais quieto entre
// CUT_FROM_S e maxSeconds (uma pausa entre palavras). null se não precisa.
export function pickCut(samples, rate, maxSeconds = REFERENCE_MAX_S) {
  if (samples.length <= maxSeconds * rate) return null
  const frame = Math.max(1, Math.round(FRAME_S * rate))
  const from = Math.floor(CUT_FROM_S * rate)
  const to = Math.floor(maxSeconds * rate) - frame
  let best = to
  let bestEnergy = Infinity
  for (let start = from; start <= to; start += frame) {
    let energy = 0
    for (let i = start; i < start + frame; i++) energy += samples[i] * samples[i]
    // <= : entre pausas iguais, a mais tardia guarda mais voz.
    if (energy <= bestEnergy) {
      bestEnergy = energy
      best = start
    }
  }
  return best + Math.floor(frame / 2)
}

// PCM16 mono WAV.
export function encodeWav(samples, rate) {
  const buf = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buf)
  const text = (offset, value) => {
    for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i))
  }
  text(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, rate, true)
  view.setUint32(28, rate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  text(36, 'data')
  view.setUint32(40, samples.length * 2, true)
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true)
  }
  return buf
}

// { file, seconds, trimmedFrom }: o arquivo original quando já é curto (ou o
// navegador não decodifica), senão um WAV com os primeiros ~12 s.
export async function shortenReference(file) {
  const Offline = globalThis.OfflineAudioContext || globalThis.webkitOfflineAudioContext
  if (!Offline) return { file, seconds: 0, trimmedFrom: 0 }
  let audio
  try {
    audio = await new Offline(1, RATE, RATE).decodeAudioData(await file.arrayBuffer())
  } catch {
    return { file, seconds: 0, trimmedFrom: 0 }
  }
  const samples = audio.getChannelData(0)
  const cut = pickCut(samples, audio.sampleRate)
  if (cut == null) return { file, seconds: audio.duration, trimmedFrom: 0 }
  const wav = encodeWav(samples.subarray(0, cut), audio.sampleRate)
  return {
    file: new File([wav], 'referencia.wav', { type: 'audio/wav' }),
    seconds: cut / audio.sampleRate,
    trimmedFrom: audio.duration,
  }
}
