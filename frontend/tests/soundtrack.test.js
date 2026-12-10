import assert from 'node:assert/strict'
import test from 'node:test'
import {
  DEFAULT_THEME,
  THEMES,
  composeTheme,
  renderTheme,
  signalStats,
} from '../src/components/soundtrack/soundtrackMusic.js'
import { DUCK_FACTOR, createSoundtrackPlayer, musicGain } from '../src/components/soundtrack/soundtrackPlayer.js'
import {
  DEFAULT_PREFS,
  FILE_THEME,
  MAX_FILE_BYTES,
  fileProblem,
  loadPrefs,
  normalizePrefs,
  savePrefs,
} from '../src/components/soundtrack/soundtrackStore.js'
import { VOICE_EVENT, createPcmPlayer, voicesActive } from '../src/pcmStream.js'

// --- música -----------------------------------------------------------------

for (const theme of THEMES) {
  test(`tema ${theme.id} soa de verdade: RMS audível, sem clip, sem NaN`, () => {
    const { samples, sampleRate, seconds } = renderTheme(theme.id)
    assert.ok(seconds >= 15, `laço curto demais: ${seconds}s`)
    assert.equal(samples.length, Math.round(seconds * sampleRate))
    const stats = signalStats(samples)
    assert.equal(stats.bad, 0)
    assert.ok(stats.rms > 0.05, `RMS baixo: ${stats.rms}`)
    assert.ok(stats.peak <= 0.81 && stats.peak > 0.5, `pico fora: ${stats.peak}`)
    // Sem trecho mudo longo: cada janela de 1 s tem som.
    for (let start = 0; start + sampleRate <= samples.length; start += sampleRate) {
      const win = signalStats(samples.subarray(start, start + sampleRate))
      assert.ok(win.rms > 0.01, `silêncio no segundo ${start / sampleRate}`)
    }
  })

  test(`tema ${theme.id} fecha o laço sem estalo`, () => {
    const { samples } = renderTheme(theme.id)
    let maxStep = 0
    for (let i = 1; i < samples.length; i += 1) maxStep = Math.max(maxStep, Math.abs(samples[i] - samples[i - 1]))
    const seam = Math.abs(samples[0] - samples[samples.length - 1])
    assert.ok(seam <= maxStep, `salto na emenda ${seam} > maior passo interno ${maxStep}`)
  })
}

test('temas são determinísticos e diferentes entre si', () => {
  const a = renderTheme(DEFAULT_THEME).samples
  const b = renderTheme(DEFAULT_THEME).samples
  assert.deepEqual(a.subarray(0, 4000), b.subarray(0, 4000))
  const ids = THEMES.map((theme) => theme.id)
  assert.equal(new Set(ids).size, ids.length)
  const firstNotes = THEMES.map((theme) => composeTheme(theme).notes.filter((n) => n.voice === 'pluck').slice(0, 8).map((n) => n.midi).join(','))
  assert.equal(new Set(firstNotes).size, THEMES.length)
})

test('energia concentrada em tons musicais, não ruído branco', () => {
  // Ruído branco tem ~50% de cruzamentos por zero; música tonal bem menos.
  const { samples } = renderTheme('lareira')
  let crossings = 0
  for (let i = 1; i < samples.length; i += 1) if ((samples[i] >= 0) !== (samples[i - 1] >= 0)) crossings += 1
  assert.ok(crossings / samples.length < 0.15, `taxa de cruzamento ${crossings / samples.length}`)
})

// --- preferências -----------------------------------------------------------

function memoryStorage() {
  const map = new Map()
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    map,
  }
}

test('começa em silêncio e guarda por campanha', () => {
  const storage = memoryStorage()
  assert.deepEqual(loadPrefs('a', storage), { ...DEFAULT_PREFS })
  assert.equal(DEFAULT_PREFS.enabled, false)
  savePrefs('a', { enabled: true, volume: 0.8, theme: 'cripta' }, storage)
  assert.deepEqual(loadPrefs('a', storage), { enabled: true, volume: 0.8, theme: 'cripta' })
  assert.deepEqual(loadPrefs('b', storage), { ...DEFAULT_PREFS })
})

test('preferência estragada ou sem armazenamento volta ao padrão', () => {
  const storage = memoryStorage()
  storage.setItem('aidl:trilha:v1:x', '{quebrado')
  assert.deepEqual(loadPrefs('x', storage), { ...DEFAULT_PREFS })
  assert.deepEqual(normalizePrefs({ enabled: 'sim', volume: 7, theme: 'nada' }), { enabled: false, volume: 1, theme: DEFAULT_THEME })
  assert.equal(normalizePrefs({ theme: FILE_THEME }).theme, FILE_THEME)
  const throwing = { getItem() { throw new Error('bloqueado') }, setItem() { throw new Error('cota') } }
  assert.deepEqual(loadPrefs('x', throwing), { ...DEFAULT_PREFS })
  assert.equal(savePrefs('x', DEFAULT_PREFS, throwing), false)
})

test('arquivo do jogador: só áudio, não vazio, até o limite', () => {
  assert.equal(fileProblem({ name: 'tema.mp3', type: 'audio/mpeg', size: 1000 }), null)
  assert.equal(fileProblem({ name: 'tema.flac', type: '', size: 1000 }), null)
  assert.match(fileProblem({ name: 'foto.png', type: 'image/png', size: 1000 }), /áudio/)
  assert.match(fileProblem({ name: 'v.ogg', type: 'audio/ogg', size: 0 }), /vazio/)
  assert.match(fileProblem({ name: 'v.ogg', type: 'audio/ogg', size: MAX_FILE_BYTES + 1 }), /grande/)
  assert.match(fileProblem(null), /Nenhum/)
})

// --- tocador com Web Audio falso -------------------------------------------

function fakeParam(value = 0) {
  const param = {
    value,
    setValueAtTime(v) { param.value = v },
    setTargetAtTime(v) { param.value = v },
    cancelScheduledValues() {},
  }
  return param
}

function fakeAudio({ allowResume = true } = {}) {
  const made = { contexts: [], sources: [], elements: [] }
  class Ctx {
    constructor() {
      this.state = 'suspended'
      this.currentTime = 0
      this.destination = {}
      made.contexts.push(this)
    }
    async resume() { if (allowResume) this.state = 'running' }
    async suspend() { this.state = 'suspended' }
    close() { this.state = 'closed' }
    createGain() { return { gain: fakeParam(1), connect() {}, disconnect() {} } }
    createAnalyser() {
      return {
        fftSize: 1024,
        connect() {},
        getFloatTimeDomainData(out) { out.fill(0.1) },
      }
    }
    createBuffer(channels, length, sampleRate) {
      const data = new Float32Array(length)
      return { length, sampleRate, getChannelData: () => data, data }
    }
    createBufferSource() {
      const node = { started: false, stopped: false, connect() {}, disconnect() {}, start() { node.started = true }, stop() { node.stopped = true } }
      made.sources.push(node)
      return node
    }
    createMediaElementSource() { return { connect() {}, disconnect() {} } }
  }
  return { Ctx, made }
}

test('ganho: curva de volume e abaixamento para a voz', () => {
  assert.equal(musicGain(0, false), 0)
  assert.equal(musicGain(1, false), 1)
  assert.equal(musicGain(0.5, false), 0.25)
  assert.ok(Math.abs(musicGain(1, true) - DUCK_FACTOR) < 1e-9)
  assert.equal(musicGain(5, false), 1)
})

test('nada é criado antes de play; tema toca em laço com sinal', async () => {
  const { Ctx, made } = fakeAudio()
  const states = []
  const player = createSoundtrackPlayer({ AudioContextImpl: Ctx, onState: (s) => states.push(s) })
  assert.equal(made.contexts.length, 0)
  player.setVolume(1)
  await player.playTheme('estrada')
  assert.equal(made.contexts.length, 1)
  const [src] = made.sources
  assert.ok(src.started && src.loop)
  assert.ok(signalStats(src.buffer.data).rms > 0.05, 'buffer entregue ao Web Audio está mudo')
  assert.equal(player.state, 'playing')
  assert.ok(player.level() > 0)
  player.setDucked(true)
  assert.equal(player.ducked, true)
  player.stop()
  assert.ok(src.stopped)
  assert.equal(player.state, 'idle')
  player.dispose()
  assert.equal(made.contexts[0].state, 'closed')
})

test('autoplay bloqueado vira "blocked" e um gesto solta', async () => {
  const { Ctx, made } = fakeAudio({ allowResume: false })
  const player = createSoundtrackPlayer({ AudioContextImpl: Ctx })
  await player.playTheme('cripta')
  assert.equal(player.state, 'blocked')
  assert.equal(player.level(), 0)
  // O navegador libera depois do gesto.
  made.contexts[0].resume = async function resume() { this.state = 'running' }
  await player.resume()
  assert.equal(player.state, 'playing')
  player.dispose()
})

test('aba escondida pausa e volta', async () => {
  const { Ctx } = fakeAudio()
  const player = createSoundtrackPlayer({ AudioContextImpl: Ctx })
  await player.playTheme('lareira')
  await player.suspend()
  assert.equal(player.state, 'paused')
  await player.resume()
  assert.equal(player.state, 'playing')
  player.dispose()
})

test('arquivo do jogador toca por <audio> em laço e libera a URL ao parar', async () => {
  const { Ctx } = fakeAudio()
  const revoked = []
  const element = { loop: false, play: async () => {}, pause() {}, removeAttribute() {}, load() {} }
  const player = createSoundtrackPlayer({
    AudioContextImpl: Ctx,
    createAudioElement: () => element,
    createObjectURL: () => 'blob:trilha',
    revokeObjectURL: (url) => revoked.push(url),
  })
  await player.playFile({ size: 10 })
  assert.equal(element.loop, true)
  assert.equal(element.src, 'blob:trilha')
  assert.equal(player.state, 'playing')
  player.dispose()
  assert.deepEqual(revoked, ['blob:trilha'])
})

test('arquivo que o navegador não toca vira "error"', async () => {
  const { Ctx } = fakeAudio()
  const element = { play: async () => { const e = new Error('x'); e.name = 'NotSupportedError'; throw e }, pause() {}, removeAttribute() {}, load() {} }
  const player = createSoundtrackPlayer({
    AudioContextImpl: Ctx,
    createAudioElement: () => element,
    createObjectURL: () => 'blob:x',
    revokeObjectURL: () => {},
  })
  await player.playFile({ size: 10 })
  assert.equal(player.state, 'error')
  player.dispose()
})

test('sem Web Audio o play falha alto, sem tocar nada', async () => {
  const player = createSoundtrackPlayer({ AudioContextImpl: undefined })
  await assert.rejects(() => player.playTheme('lareira'), /Web Audio/)
})

// --- sinal de voz do pcmStream ----------------------------------------------

test('player PCM avisa quando a voz começa e termina', async () => {
  const events = []
  const prevWindow = globalThis.window
  const prevCtx = globalThis.AudioContext
  const prevNode = globalThis.AudioWorkletNode
  globalThis.window = { dispatchEvent: (e) => { events.push([e.type, e.detail.active]); return true }, addEventListener() {}, removeEventListener() {} }
  globalThis.AudioContext = class {
    constructor() { this.state = 'running'; this.destination = {}; this.audioWorklet = { addModule: async () => {} } }
    async resume() {}
    close() {}
  }
  globalThis.AudioWorkletNode = class { constructor() { this.port = { postMessage() {} } } connect() {} disconnect() {} }
  try {
    const a = createPcmPlayer()
    const b = createPcmPlayer()
    await a.start(24000)
    await b.start(24000)
    assert.equal(voicesActive(), 2)
    a.stop()
    assert.equal(voicesActive(), 1)
    b.stop()
    b.stop()
    assert.equal(voicesActive(), 0)
    assert.deepEqual(events, [[VOICE_EVENT, true], [VOICE_EVENT, false]])
  } finally {
    globalThis.window = prevWindow
    globalThis.AudioContext = prevCtx
    globalThis.AudioWorkletNode = prevNode
  }
})
