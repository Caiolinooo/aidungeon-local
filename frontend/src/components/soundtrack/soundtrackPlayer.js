// Tocador da trilha: um AudioContext próprio, separado do da narração.
//
// fonte (laço sintetizado ou <audio> de um arquivo) → ganho da fonte
//   → ganho da música (volume² × abaixamento) → analisador → saída
//
// Trocar de música com outra tocando cruza as duas: a antiga some enquanto
// a nova entra, cada uma no seu ganho. Parar (stop) corta na hora.
//
// Nunca cria som sem play() vindo do componente. Se o navegador segura o
// contexto em "suspended" (autoplay), o estado vira 'blocked' e o próximo
// gesto do jogador chama resume().

import { renderTheme } from './soundtrackMusic.js'

export const DUCK_FACTOR = 0.3
export const CROSSFADE_SECONDS = 1.6
const RAMP = 0.25 // constante de tempo do volume, em segundos
const RESUME_WAIT_MS = 350

// Volume do controle (0–1) para ganho: curva quadrática soa mais linear.
export function musicGain(volume, ducked) {
  const v = Math.min(1, Math.max(0, Number(volume) || 0))
  return v * v * (ducked ? DUCK_FACTOR : 1)
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export function createSoundtrackPlayer({
  AudioContextImpl = globalThis.AudioContext || globalThis.webkitAudioContext,
  createAudioElement = () => new Audio(),
  createObjectURL = (blob) => URL.createObjectURL(blob),
  revokeObjectURL = (url) => URL.revokeObjectURL(url),
  onState = () => {},
  crossfadeSeconds = CROSSFADE_SECONDS,
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (id) => clearTimeout(id),
} = {}) {
  let ctx = null
  let gain = null
  let analyser = null
  // Voz: { source, element, elementNode, url, fade, timer }. `current` é a
  // que vale; `leaving` são as que ainda estão sumindo no cruzamento.
  let current = null
  let leaving = []
  let volume = 0.5
  let ducked = false
  let state = 'idle'
  let disposed = false
  let token = 0
  const buffers = new Map()

  const setState = (next, detail) => {
    state = next
    try { onState(next, detail) } catch { /* callback do componente */ }
  }

  const ensureContext = () => {
    if (ctx && ctx.state !== 'closed') return ctx
    if (!AudioContextImpl) throw new Error('Web Audio indisponível neste navegador.')
    ctx = new AudioContextImpl()
    gain = ctx.createGain()
    gain.gain.value = 0
    analyser = ctx.createAnalyser()
    analyser.fftSize = 1024
    gain.connect(analyser)
    analyser.connect(ctx.destination)
    return ctx
  }

  // fromZero: entrada suave de uma fonte nova, sem estalo.
  const applyGain = (fromZero = false) => {
    if (!gain || !ctx) return
    const target = musicGain(volume, ducked)
    const param = gain.gain
    try {
      if (fromZero) {
        param.cancelScheduledValues(ctx.currentTime)
        param.setValueAtTime(0, ctx.currentTime)
      }
      param.setTargetAtTime(target, ctx.currentTime, RAMP)
    } catch {
      param.value = target
    }
  }

  const killVoice = (voice) => {
    if (!voice) return
    if (voice.timer != null) clearTimer(voice.timer)
    voice.timer = null
    if (voice.source) {
      try { voice.source.stop() } catch { /* já parado */ }
      try { voice.source.disconnect() } catch { /* já desligado */ }
    }
    if (voice.element) {
      try { voice.element.pause() } catch { /* elemento já parado */ }
      try { voice.elementNode?.disconnect() } catch { /* já desligado */ }
      voice.element.removeAttribute?.('src')
      try { voice.element.load?.() } catch { /* sem mídia */ }
    }
    try { voice.fade?.disconnect() } catch { /* já desligado */ }
    if (voice.url) revokeObjectURL(voice.url)
    voice.source = null
    voice.element = null
    voice.url = null
  }

  const stopSources = () => {
    killVoice(current)
    current = null
    for (const voice of leaving) killVoice(voice)
    leaving = []
  }

  const ramp = (param, from, to, seconds) => {
    try {
      param.cancelScheduledValues(ctx.currentTime)
      param.setValueAtTime(from, ctx.currentTime)
      param.linearRampToValueAtTime(to, ctx.currentTime + seconds)
    } catch {
      param.value = to
    }
  }

  // Abre lugar para uma música nova. Devolve o ganho dela e se houve
  // cruzamento (aí o ganho geral não volta a zero: a antiga ainda soa).
  const openVoice = () => {
    const crossing = Boolean(current) && state === 'playing' && crossfadeSeconds > 0
      && ctx.state === 'running'
    if (crossing) {
      const old = current
      ramp(old.fade.gain, old.fade.gain.value, 0, crossfadeSeconds)
      old.timer = setTimer(() => {
        leaving = leaving.filter((voice) => voice !== old)
        killVoice(old)
      }, crossfadeSeconds * 1000 + 80)
      leaving.push(old)
      current = null
    } else {
      stopSources()
    }
    const fade = ctx.createGain()
    fade.connect(gain)
    if (crossing) ramp(fade.gain, 0, 1, crossfadeSeconds)
    else fade.gain.value = 1
    current = { source: null, element: null, elementNode: null, url: null, fade, timer: null }
    return { voice: current, crossing }
  }

  // Tenta tirar o contexto de "suspended". true se está rodando.
  const tryResume = async () => {
    if (!ctx) return false
    if (ctx.state === 'running') return true
    try {
      await Promise.race([ctx.resume(), wait(RESUME_WAIT_MS)])
    } catch { /* bloqueado */ }
    return ctx.state === 'running'
  }

  const settle = async (id) => {
    const running = await tryResume()
    if (disposed || id !== token) return
    const element = current?.element
    if (element) {
      try {
        await element.play()
      } catch (err) {
        if (disposed || id !== token) return
        if (err?.name === 'NotAllowedError') {
          setState('blocked')
          return
        }
        setState('error', err)
        return
      }
    }
    if (disposed || id !== token) return
    setState(running ? 'playing' : 'blocked')
  }

  const themeBuffer = (themeId) => {
    if (buffers.has(themeId)) return buffers.get(themeId)
    const rendered = renderTheme(themeId)
    const buffer = ctx.createBuffer(1, rendered.samples.length, rendered.sampleRate)
    if (buffer.copyToChannel) buffer.copyToChannel(rendered.samples, 0)
    else buffer.getChannelData(0).set(rendered.samples)
    buffers.set(themeId, buffer)
    return buffer
  }

  return {
    get state() {
      return state
    },

    async playTheme(themeId) {
      if (disposed) return
      const id = ++token
      ensureContext()
      const buffer = themeBuffer(themeId)
      const { voice, crossing } = openVoice()
      const node = ctx.createBufferSource()
      node.buffer = buffer
      node.loop = true
      node.connect(voice.fade)
      voice.source = node
      applyGain(!crossing)
      node.start()
      await settle(id)
    },

    // blob: File/Blob de áudio (arquivo do jogador ou faixa do servidor).
    // Toca em laço pelo <audio>.
    async playFile(blob) {
      if (disposed) return
      const id = ++token
      ensureContext()
      const { voice, crossing } = openVoice()
      const audio = createAudioElement()
      audio.loop = true
      audio.preload = 'auto'
      voice.url = createObjectURL(blob)
      audio.src = voice.url
      voice.element = audio
      voice.elementNode = ctx.createMediaElementSource(audio)
      voice.elementNode.connect(voice.fade)
      applyGain(!crossing)
      await settle(id)
    },

    // Depois de um bloqueio: chamado num gesto do jogador.
    async resume() {
      if (disposed || !ctx || !current) return
      const id = token
      await settle(id)
    },

    // Aba escondida: para o relógio de áudio sem perder a fonte.
    async suspend() {
      if (!ctx || ctx.state !== 'running') return
      try { current?.element?.pause() } catch { /* já pausado */ }
      try { await ctx.suspend() } catch { /* já suspenso */ }
      if (!disposed && current) setState('paused')
    },

    stop() {
      token += 1
      stopSources()
      if (ctx && ctx.state === 'running') ctx.suspend().catch(() => {})
      if (!disposed) setState('idle')
    },

    setVolume(value) {
      volume = Math.min(1, Math.max(0, Number(value) || 0))
      applyGain()
    },

    setDucked(value) {
      ducked = Boolean(value)
      applyGain()
    },

    get ducked() {
      return ducked
    },

    // RMS do que está saindo (0 se nada). Serve ao indicador "tem som".
    level() {
      if (!analyser || !ctx || ctx.state !== 'running') return 0
      const data = new Float32Array(analyser.fftSize)
      analyser.getFloatTimeDomainData(data)
      let sum = 0
      for (let i = 0; i < data.length; i += 1) sum += data[i] * data[i]
      return Math.sqrt(sum / data.length)
    },

    dispose() {
      if (disposed) return
      token += 1
      stopSources()
      disposed = true
      buffers.clear()
      if (ctx) {
        try { ctx.close() } catch { /* já fechado */ }
      }
      ctx = null
      gain = null
      analyser = null
    },
  }
}
