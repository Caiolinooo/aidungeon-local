import assert from 'node:assert/strict'
import test from 'node:test'
import {
  applyVoiceOutput, clampVolume, getVoiceOutput, normalizeVoiceOutput, onVoiceOutput,
  resetVoiceOutputForTests, setVoiceOutput, speedLabel, voiceOutputBody, volumeLabel,
} from '../src/voiceOutput.js'
import { createPcmPlayer, resetPcmPlaybackForTests } from '../src/pcmStream.js'
import { createLineVoice, lineParts, speakableLine } from '../src/lineVoice.js'
import { combineSpeed } from '../src/timeStretch.js'

test('velocidade e volume ficam dentro da faixa', () => {
  assert.deepEqual(normalizeVoiceOutput({ speed: 9, volume: -3 }), { speed: 2, volume: 0 })
  assert.deepEqual(normalizeVoiceOutput({ speed: 0.1, volume: 7 }), { speed: 0.5, volume: 1.5 })
  assert.deepEqual(normalizeVoiceOutput({ speed: 'x', volume: null }), { speed: 1, volume: 1 })
  assert.deepEqual(normalizeVoiceOutput(null), { speed: 1, volume: 1 })
  assert.equal(clampVolume('abc'), 1)
})

test('a resposta do servidor e o corpo gravado usam os mesmos nomes', () => {
  assert.deepEqual(normalizeVoiceOutput({ voice_speed: 1.25, voice_volume: 0.6 }), { speed: 1.25, volume: 0.6 })
  assert.deepEqual(voiceOutputBody({ speed: 1.5, volume: 0.8 }), { voice_speed: 1.5, voice_volume: 0.8 })
})

test('mudar a preferência avisa quem está ouvindo, uma vez por mudança', () => {
  resetVoiceOutputForTests()
  const seen = []
  const off = onVoiceOutput((prefs) => seen.push(prefs))
  setVoiceOutput({ speed: 1.5 })
  setVoiceOutput({ speed: 1.5 })
  setVoiceOutput({ volume: 0.4 })
  off()
  setVoiceOutput({ volume: 1 })
  assert.deepEqual(seen, [{ speed: 1.5, volume: 1 }, { speed: 1.5, volume: 0.4 }])
  assert.deepEqual(getVoiceOutput(), { speed: 1.5, volume: 1 })
  resetVoiceOutputForTests()
})

test('rótulos em português', () => {
  assert.equal(speedLabel(1), '1×')
  assert.equal(speedLabel(1.25), '1,25×')
  assert.equal(volumeLabel(0.8), '80%')
  assert.equal(volumeLabel(1.5), '150%')
})

test('a prévia em <audio> recebe velocidade sem mudar o tom e volume até 100%', () => {
  resetVoiceOutputForTests()
  setVoiceOutput({ speed: 1.5, volume: 1.4 })
  const audio = applyVoiceOutput({})
  assert.equal(audio.playbackRate, 1.5)
  assert.equal(audio.preservesPitch, true)
  assert.equal(audio.volume, 1)
  setVoiceOutput({ volume: 0.3 })
  assert.equal(applyVoiceOutput({}).volume, 0.3)
  resetVoiceOutputForTests()
})

// AudioContext de mentira com ganho; guarda o que o player manda ao worklet.
function installAudio() {
  resetPcmPlaybackForTests()
  const posted = []
  const gains = []
  class FakeContext {
    constructor(opts = {}) {
      this.sampleRate = opts.sampleRate || 48000
      this.state = 'running'
      this.destination = { name: 'saida' }
      this.audioWorklet = { addModule: async () => {} }
    }

    createGain() {
      const gain = { gain: { value: 1 }, to: null, connect(dest) { this.to = dest }, disconnect() { this.to = null } }
      gains.push(gain)
      return gain
    }

    resume() { return Promise.resolve() }

    close() { return Promise.resolve() }
  }
  class FakeNode {
    constructor() {
      this.to = null
      this.port = { onmessage: null, postMessage: (msg) => posted.push(msg) }
    }

    connect(dest) { this.to = dest }

    disconnect() { this.to = null }
  }
  globalThis.AudioContext = FakeContext
  globalThis.AudioWorkletNode = FakeNode
  globalThis.window = { addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }
  return { posted, gains }
}

function tone(seconds, rate = 24000) {
  const out = new Int16Array(Math.round(seconds * rate))
  for (let i = 0; i < out.length; i++) out[i] = Math.round(9000 * Math.sin((2 * Math.PI * 180 * i) / rate))
  return out
}

function audioSamples(posted) {
  return posted.filter((msg) => msg.type === 'audio').reduce((sum, msg) => sum + msg.data.byteLength / 2, 0)
}

async function playTone(speed) {
  resetVoiceOutputForTests()
  setVoiceOutput({ speed })
  const fake = installAudio()
  const player = createPcmPlayer()
  await player.start(24000)
  const pcm = tone(1)
  for (let at = 0; at < pcm.length; at += 4096) player.write(pcm.slice(at, at + 4096).buffer)
  player.finish()
  const samples = audioSamples(fake.posted)
  const last = fake.posted[fake.posted.length - 1]
  player.stop()
  resetPcmPlaybackForTests()
  resetVoiceOutputForTests()
  return { samples, last }
}

test('a 1× o player entrega o áudio como chegou', async () => {
  const { samples, last } = await playTone(1)
  assert.equal(samples, 24000)
  assert.equal(last.type, 'finish')
})

test('a 1,5× a mesma fala dura dois terços; a 0,5× dura o dobro', async () => {
  const fast = await playTone(1.5)
  assert.ok(Math.abs(fast.samples - 16000) < 400, String(fast.samples))
  assert.equal(fast.last.type, 'finish')
  const slow = await playTone(0.5)
  assert.ok(Math.abs(slow.samples - 48000) < 400, String(slow.samples))
})

test('o volume entra num ganho e muda na fala que já está tocando', async () => {
  resetVoiceOutputForTests()
  setVoiceOutput({ volume: 0.5 })
  const fake = installAudio()
  const player = createPcmPlayer()
  await player.start(24000)
  assert.equal(fake.gains.length, 1)
  assert.equal(fake.gains[0].gain.value, 0.5)
  assert.equal(fake.gains[0].to.name, 'saida')
  setVoiceOutput({ volume: 1.2 })
  assert.equal(fake.gains[0].gain.value, 1.2)
  player.stop()
  // Parado, o ganho deste player não é mais mexido.
  setVoiceOutput({ volume: 0.1 })
  assert.equal(fake.gains[0].gain.value, 1.2)
  resetPcmPlaybackForTests()
  resetVoiceOutputForTests()
})

test('a linha falada perde marcação e vai com a voz do card', () => {
  assert.equal(speakableLine('> *Sorri* e   diz:\n"Venha."'), 'Sorri e diz: "Venha."')
  assert.deepEqual(lineParts('', 'v1'), [])
  const parts = lineParts('Eu guardo a chave.', 'clone-7')
  assert.equal(parts.length, 1)
  assert.equal(parts[0].voice, 'clone-7')
  assert.equal(parts[0].text, 'Eu guardo a chave.')
  assert.equal(lineParts('Sem voz no card.')[0].voice, null)
})

function fakeLineDeps(log) {
  return {
    ttsStream: async (part) => {
      log.push(['tts', part.text, part.voice])
      return { part }
    },
    readAhead: (res) => res,
    readWav: async (response, { onFormat, onSamples }) => {
      onFormat({ sampleRate: 24000 })
      onSamples(new ArrayBuffer(8))
    },
    createPlayer: ({ onEnded }) => ({
      start() {},
      write() { log.push(['write']) },
      finish() { log.push(['finish']); setTimeout(onEnded, 0) },
      stop() { log.push(['stop']) },
    }),
  }
}

test('falar uma linha passa por carregando, tocando e volta ao repouso', async () => {
  installAudio()
  const log = []
  const states = []
  const voice = createLineVoice({
    adventureId: 'a1',
    onState: (state, key) => states.push([state, key]),
    deps: fakeLineDeps(log),
  })
  const ok = await voice.speak('Eu guardo a chave.', { voice: 'clone-7', key: 3 })
  assert.equal(ok, true)
  assert.deepEqual(states, [['loading', 3], ['playing', 3], ['idle', 3]])
  assert.deepEqual(log[0], ['tts', 'Eu guardo a chave.', 'clone-7'])
  assert.equal(voice.speaking, null)
})

test('falar outra linha corta a anterior; parar avisa a tela', async () => {
  installAudio()
  const log = []
  const states = []
  const deps = fakeLineDeps(log)
  // A primeira fala nunca termina sozinha.
  deps.createPlayer = () => ({ start() {}, write() {}, finish() {}, stop() { log.push(['stop']) } })
  const voice = createLineVoice({ onState: (state, key) => states.push([state, key]), deps })
  const first = voice.speak('Primeira fala.', { key: 'a' })
  await new Promise((resolve) => setTimeout(resolve, 5))
  assert.equal(voice.speaking, 'a')
  const second = voice.speak('Segunda fala.', { key: 'b' })
  await new Promise((resolve) => setTimeout(resolve, 5))
  assert.equal(voice.speaking, 'b')
  voice.stop()
  assert.equal(voice.speaking, null)
  assert.deepEqual(states.filter(([state]) => state === 'idle'), [['idle', 'a'], ['idle', 'b']])
  assert.ok(log.some(([name]) => name === 'stop'))
  // As promessas pendentes não travam o teste: as falas cortadas ficam sem fim.
  void first
  void second
})

test('erro da voz chega a quem chamou e a linha volta ao repouso', async () => {
  installAudio()
  const errors = []
  const states = []
  const voice = createLineVoice({
    onState: (state) => states.push(state),
    onError: (err) => errors.push(err.message),
    deps: { ...fakeLineDeps([]), ttsStream: async () => { throw new Error('voz desligada') } },
  })
  assert.equal(await voice.speak('Oi.'), false)
  assert.deepEqual(errors, ['voz desligada'])
  assert.deepEqual(states, ['loading', 'idle'])
})

// ---- Velocidade da voz do mundo: vale ao tocar, vezes a de quem ouve ----

test('a velocidade da voz multiplica a de quem ouve e fica entre 0,5× e 2×', () => {
  assert.equal(combineSpeed(1, 1), 1)
  assert.equal(combineSpeed(1.5, 0.8), 1.2)
  assert.equal(combineSpeed(1, 1.25), 1.25)
  assert.equal(combineSpeed(2, 1.5), 2)
  assert.equal(combineSpeed(0.5, 0.5), 0.5)
  // Sem velocidade própria (narrador, voz sem ajuste) vale só a de quem ouve.
  for (const none of [undefined, null, 0, 'x', NaN]) assert.equal(combineSpeed(1.5, none), 1.5)
})

async function playToneWithVoice(listener, voiceSpeed) {
  resetVoiceOutputForTests()
  setVoiceOutput({ speed: listener })
  const fake = installAudio()
  const player = createPcmPlayer({ speed: voiceSpeed })
  await player.start(24000)
  const pcm = tone(1)
  for (let at = 0; at < pcm.length; at += 4096) player.write(pcm.slice(at, at + 4096).buffer)
  player.finish()
  const samples = audioSamples(fake.posted)
  player.stop()
  resetPcmPlaybackForTests()
  resetVoiceOutputForTests()
  return samples
}

test('uma voz do mundo a 0,8× dura mais; com quem ouve a 1,25× volta ao tamanho de origem', async () => {
  const slow = await playToneWithVoice(1, 0.8)
  assert.ok(Math.abs(slow - 30000) < 500, String(slow))
  const fast = await playToneWithVoice(1, 1.6)
  assert.ok(Math.abs(fast - 15000) < 500, String(fast))
  // 1,25 × 0,8 = 1: o áudio passa como chegou.
  assert.equal(await playToneWithVoice(1.25, 0.8), 24000)
})

test('a prévia em <audio> toca na velocidade da voz vezes a de quem ouve, sem mudar o tom', () => {
  resetVoiceOutputForTests()
  setVoiceOutput({ speed: 1.5 })
  const audio = applyVoiceOutput({}, 0.8)
  assert.equal(audio.playbackRate, 1.2)
  assert.equal(audio.preservesPitch, true)
  assert.equal(applyVoiceOutput({}).playbackRate, 1.5)
  resetVoiceOutputForTests()
})

test('cada trecho do plano toca na velocidade da voz do seu NPC; o narrador em 1×', async () => {
  installAudio()
  const speeds = []
  const deps = fakeLineDeps([])
  const base = deps.createPlayer
  deps.createPlayer = (options) => {
    speeds.push(options.speed)
    return base(options)
  }
  deps.plan = async () => ({ segments: [
    { text: 'Devagar', voice: 'M1', speed: 0.8, emotion: null },
    { text: 'disse o velho.', voice: null, speed: 1, emotion: null },
    { text: 'Depressa!', voice: 'M1', speed: 1.3, emotion: null },
  ] })
  const voice = createLineVoice({ adventureId: 'a1', deps })
  assert.equal(await voice.speak('"Devagar", disse o velho. "Depressa!"', { plan: true }), true)
  assert.deepEqual(speeds, [0.8, 1, 1.3])
  // Linha solta com a voz do card: a velocidade dada vale para ela.
  speeds.length = 0
  assert.equal(await voice.speak('Eu guardo a chave.', { voice: 'M1', speed: 0.8 }), true)
  assert.deepEqual(speeds, [0.8])
  assert.equal(lineParts('Oi.', 'M1')[0].speed, 1)
})
