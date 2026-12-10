// Tocador da trilha: um AudioContext próprio, separado do da narração.
//
// fonte (laço sintetizado ou <audio> do arquivo do jogador)
//   → ganho da música (volume² × abaixamento) → analisador → saída
//
// Nunca cria som sem play() vindo do componente. Se o navegador segura o
// contexto em "suspended" (autoplay), o estado vira 'blocked' e o próximo
// gesto do jogador chama resume().

import { renderTheme } from './soundtrackMusic.js'

export const DUCK_FACTOR = 0.3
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
} = {}) {
  let ctx = null
  let gain = null
  let analyser = null
  let source = null // AudioBufferSourceNode do tema
  let element = null // <audio> do arquivo do jogador
  let elementNode = null
  let elementUrl = null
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

  const stopSources = () => {
    if (source) {
      try { source.stop() } catch { /* já parado */ }
      try { source.disconnect() } catch { /* já desligado */ }
      source = null
    }
    if (element) {
      try { element.pause() } catch { /* elemento já parado */ }
      try { elementNode?.disconnect() } catch { /* já desligado */ }
      element.removeAttribute?.('src')
      try { element.load?.() } catch { /* sem mídia */ }
      element = null
      elementNode = null
    }
    if (elementUrl) {
      revokeObjectURL(elementUrl)
      elementUrl = null
    }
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
      stopSources()
      const node = ctx.createBufferSource()
      node.buffer = themeBuffer(themeId)
      node.loop = true
      node.connect(gain)
      source = node
      applyGain(true)
      node.start()
      await settle(id)
    },

    // blob: File/Blob de áudio do jogador. Toca em laço pelo <audio>.
    async playFile(blob) {
      if (disposed) return
      const id = ++token
      ensureContext()
      stopSources()
      const audio = createAudioElement()
      audio.loop = true
      audio.preload = 'auto'
      elementUrl = createObjectURL(blob)
      audio.src = elementUrl
      element = audio
      elementNode = ctx.createMediaElementSource(audio)
      elementNode.connect(gain)
      applyGain(true)
      await settle(id)
    },

    // Depois de um bloqueio: chamado num gesto do jogador.
    async resume() {
      if (disposed || !ctx || (!source && !element)) return
      const id = token
      await settle(id)
    },

    // Aba escondida: para o relógio de áudio sem perder a fonte.
    async suspend() {
      if (!ctx || ctx.state !== 'running') return
      try { element?.pause() } catch { /* já pausado */ }
      try { await ctx.suspend() } catch { /* já suspenso */ }
      if (!disposed && (source || element)) setState('paused')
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
