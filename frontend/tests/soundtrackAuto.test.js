import assert from 'node:assert/strict'
import test from 'node:test'
import {
  USE_THEMES,
  applyTurnMusic,
  chooseSource,
  formatDuration,
  generationHelp,
  placeUse,
  sortTracks,
  sourceKey,
  sourceLine,
  themeForUse,
  useLabel,
  useSelectValue,
} from '../src/components/soundtrack/soundtrackAuto.js'
import { THEMES, renderTheme, themeById } from '../src/components/soundtrack/soundtrackMusic.js'
import { CROSSFADE_SECONDS, createSoundtrackPlayer } from '../src/components/soundtrack/soundtrackPlayer.js'
import {
  AUTO_THEME,
  DEFAULT_PREFS,
  FILE_THEME,
  hasPrefs,
  loadPrefs,
  normalizePrefs,
  savePrefs,
  trackIdOf,
  trackTheme,
} from '../src/components/soundtrack/soundtrackStore.js'
import { fileSafe, themeWav, wavFromSamples } from '../src/components/soundtrack/soundtrackWav.js'

const TRACKS = [
  { id: 't1', name: 'Briga', use: 'combate' },
  { id: 't2', name: 'Cais', use: 'local:Porto Cinzento' },
  { id: 't3', name: 'Final', use: '' },
]
const auto = { enabled: true, volume: 0.5, theme: AUTO_THEME }

// --- preferência -------------------------------------------------------------

test('preferência aceita automática e faixa do servidor sem mudar o padrão antigo', () => {
  assert.deepEqual(normalizePrefs(null), { ...DEFAULT_PREFS })
  assert.equal(DEFAULT_PREFS.theme, THEMES[0].id)
  assert.equal(normalizePrefs({ theme: AUTO_THEME }).theme, AUTO_THEME)
  assert.equal(normalizePrefs({ theme: trackTheme('abc123') }).theme, 'faixa:abc123')
  assert.equal(normalizePrefs({ theme: 'faixa:' }).theme, DEFAULT_PREFS.theme)
  assert.equal(normalizePrefs({ theme: 'faixa:<script>' }).theme, DEFAULT_PREFS.theme)
  assert.equal(trackIdOf('faixa:abc123'), 'abc123')
  assert.equal(trackIdOf('cripta'), '')
  const items = new Map()
  const storage = { getItem: (key) => (items.has(key) ? items.get(key) : null), setItem: (key, value) => items.set(key, value) }
  assert.equal(hasPrefs('a', storage), false)
  savePrefs('a', { enabled: true, volume: 0.4, theme: AUTO_THEME }, storage)
  assert.equal(hasPrefs('a', storage), true)
  assert.deepEqual(loadPrefs('a', storage), { enabled: true, volume: 0.4, theme: AUTO_THEME })
  assert.equal(hasPrefs('a', { getItem() { throw new Error('bloqueado') } }), false)
})

// --- escolha da música ---------------------------------------------------------

test('automática: faixa do servidor, tema do mundo, tema da cena, tema do uso', () => {
  const now = { use: 'combate', reason: 'combate', track: TRACKS[0], theme: null }
  assert.deepEqual(chooseSource({ prefs: auto, now, tracks: TRACKS }),
    { kind: 'track', id: 't1', title: 'Briga', why: 'combate' })
  // Sem faixa: o tema embutido que o mundo declarou.
  assert.deepEqual(chooseSource({ prefs: auto, now: { use: 'exploracao', reason: 'padrao', track: null, theme: 'cripta' } }),
    { kind: 'theme', id: 'cripta', title: themeById('cripta').title, why: 'padrao' })
  // Sem nada do servidor: quem monta o controle escolheu um tema pela cena.
  const bare = { use: 'combate', reason: '', track: null, theme: null }
  assert.equal(chooseSource({ prefs: auto, now: bare, sceneTheme: 'lareira' }).id, 'lareira')
  assert.equal(chooseSource({ prefs: auto, now: bare, sceneTheme: 'lareira' }).why, 'cena')
  assert.equal(chooseSource({ prefs: auto, now: bare, sceneTheme: 'inexistente' }).id, USE_THEMES.combate)
  // Nem isso: o tema do uso; sem servidor, o da exploração.
  assert.equal(chooseSource({ prefs: auto, now: bare }).id, 'cripta')
  assert.equal(chooseSource({ prefs: auto, now: null }).id, themeForUse(undefined))
  for (const id of Object.values(USE_THEMES)) assert.ok(themeById(id), `tema ${id} não existe`)
})

test('escolha do jogador vence a cena; o que sumiu cai no tema padrão', () => {
  const now = { use: 'combate', reason: 'combate', track: TRACKS[0] }
  const manual = { enabled: true, volume: 1, theme: 'estrada' }
  assert.equal(chooseSource({ prefs: manual, now, tracks: TRACKS }).id, 'estrada')
  assert.deepEqual(chooseSource({ prefs: { ...manual, theme: trackTheme('t3') }, now, tracks: TRACKS }),
    { kind: 'track', id: 't3', title: 'Final', why: 'escolha' })
  assert.equal(chooseSource({ prefs: { ...manual, theme: trackTheme('apagada') }, tracks: TRACKS }).why, 'sumiu')
  const file = { name: 'minha.mp3', blob: {} }
  assert.deepEqual(chooseSource({ prefs: { ...manual, theme: FILE_THEME }, file }),
    { kind: 'file', id: 'arquivo', title: 'minha.mp3', why: 'escolha' })
  assert.equal(chooseSource({ prefs: { ...manual, theme: FILE_THEME }, file: null }).kind, 'theme')
})

test('mesma música não reinicia; música diferente troca', () => {
  const a = chooseSource({ prefs: auto, now: { use: 'combate', reason: 'combate', track: TRACKS[0] }, tracks: TRACKS })
  const b = chooseSource({ prefs: { ...auto, theme: trackTheme('t1') }, tracks: TRACKS })
  assert.equal(sourceKey(a), sourceKey(b))
  assert.notEqual(sourceKey(a), sourceKey(chooseSource({ prefs: auto, now: { use: 'cidade' } })))
  assert.equal(sourceKey(null), '')
  assert.equal(sourceLine(a, { auto: true }), 'Briga (combate)')
  assert.equal(sourceLine(b), 'Briga')
  assert.equal(sourceLine(null), '')
})

test('aviso de música do turno vale antes da releitura', () => {
  const now = { use: 'exploracao', reason: 'exploracao', track: null, theme: null }
  const pinned = applyTurnMusic(now, { track: 'final', turn: 3 }, TRACKS)
  assert.equal(pinned.track.id, 't3')
  assert.equal(pinned.reason, 'gatilho')
  assert.equal(applyTurnMusic(now, { track: 't1' }, TRACKS).track.id, 't1')
  assert.equal(applyTurnMusic(now, { track: 'Cripta' }, TRACKS).theme, 'cripta')
  // Faixa desconhecida, limpar ou nada: espera o servidor dizer.
  assert.equal(applyTurnMusic(now, { track: 'sumida' }, TRACKS), now)
  assert.equal(applyTurnMusic(now, { clear: true }, TRACKS), now)
  assert.equal(applyTurnMusic(now, null, TRACKS), now)
})

// --- biblioteca ------------------------------------------------------------------

test('usos têm nome claro e a lista sai em ordem de leitura', () => {
  assert.equal(useLabel('combate'), 'Combate')
  assert.equal(useLabel('criacao'), 'Criação de personagem')
  assert.equal(useLabel('local:Porto Cinzento'), 'Lugar: Porto Cinzento')
  assert.equal(useLabel(''), 'Sem uso')
  assert.equal(placeUse('  Porto   Cinzento '), 'local:Porto Cinzento')
  assert.equal(placeUse('   '), '')
  assert.equal(useSelectValue('local:Porto'), 'local')
  assert.equal(useSelectValue('tensao'), 'tensao')
  const sorted = sortTracks([...TRACKS, { id: 't4', name: 'Calma', use: 'exploracao' }, { id: 't5', name: 'Abertura', use: '' }])
  assert.deepEqual(sorted.map((track) => track.name), ['Calma', 'Briga', 'Cais', 'Abertura', 'Final'])
  assert.deepEqual(sortTracks(undefined), [])
  assert.equal(formatDuration(75.4), '1:15')
  assert.equal(formatDuration(0), '')
  assert.match(generationHelp(false), /Envie um arquivo de áudio/)
  assert.match(generationHelp(true), /nome à tomada/)
})

// --- WAV ---------------------------------------------------------------------------

test('tema embutido vira WAV PCM 16 bits válido', () => {
  const bytes = wavFromSamples(new Float32Array([0, 1, -1, 0.5, 2]), 8000)
  const view = new DataView(bytes.buffer)
  const tag = (offset) => String.fromCharCode(...bytes.slice(offset, offset + 4))
  assert.equal(bytes.length, 44 + 10)
  assert.equal(tag(0), 'RIFF')
  assert.equal(tag(8), 'WAVE')
  assert.equal(tag(36), 'data')
  assert.equal(view.getUint32(4, true), 36 + 10)
  assert.equal(view.getUint16(20, true), 1)
  assert.equal(view.getUint16(22, true), 1)
  assert.equal(view.getUint32(24, true), 8000)
  assert.equal(view.getUint16(34, true), 16)
  assert.equal(view.getUint32(40, true), 10)
  assert.deepEqual([0, 1, 2, 3, 4].map((i) => view.getInt16(44 + i * 2, true)), [0, 32767, -32768, 16384, 32767])

  const wav = themeWav('estrada')
  const rendered = renderTheme('estrada')
  assert.equal(wav.name, `${fileSafe(themeById('estrada').title)}.wav`)
  assert.equal(wav.bytes.length, 44 + rendered.samples.length * 2)
  assert.equal(new DataView(wav.bytes.buffer).getUint32(24, true), rendered.sampleRate)
  let peak = 0
  const data = new DataView(wav.bytes.buffer)
  for (let i = 0; i < 4000; i += 1) peak = Math.max(peak, Math.abs(data.getInt16(44 + i * 2, true)))
  assert.ok(peak > 500, 'o arquivo saiu mudo')
  assert.throws(() => themeWav('nada'), /desconhecido/)
  assert.equal(fileSafe('Canção do Cais!'), 'Cancao-do-Cais')
  assert.equal(fileSafe('???'), 'faixa')
})

// --- cruzamento no tocador -----------------------------------------------------------

function fakeAudio() {
  const made = { gains: [], sources: [], timers: [] }
  const param = (value) => {
    const p = {
      value,
      ramps: [],
      setValueAtTime(v) { p.value = v },
      setTargetAtTime(v) { p.value = v },
      linearRampToValueAtTime(v, at) { p.ramps.push([v, at]); p.value = v },
      cancelScheduledValues() {},
    }
    return p
  }
  class Ctx {
    constructor() { this.state = 'suspended'; this.currentTime = 10; this.destination = {} }
    async resume() { this.state = 'running' }
    async suspend() { this.state = 'suspended' }
    close() { this.state = 'closed' }
    createGain() {
      const node = { gain: param(1), connect() {}, disconnect() { node.off = true } }
      made.gains.push(node)
      return node
    }
    createAnalyser() { return { fftSize: 1024, connect() {}, getFloatTimeDomainData(out) { out.fill(0.1) } } }
    createBuffer(channels, length, sampleRate) {
      const data = new Float32Array(length)
      return { length, sampleRate, getChannelData: () => data }
    }
    createBufferSource() {
      const node = { stopped: false, connect() {}, disconnect() {}, start() {}, stop() { node.stopped = true } }
      made.sources.push(node)
      return node
    }
    createMediaElementSource() { return { connect() {}, disconnect() {} } }
  }
  return { Ctx, made }
}

test('trocar de música cruza: a antiga some aos poucos e só então para', async () => {
  const { Ctx, made } = fakeAudio()
  const revoked = []
  const element = { paused: false, play: async () => {}, pause() { element.paused = true }, removeAttribute() {}, load() {} }
  const player = createSoundtrackPlayer({
    AudioContextImpl: Ctx,
    createAudioElement: () => element,
    createObjectURL: () => 'blob:faixa',
    revokeObjectURL: (url) => revoked.push(url),
    setTimer: (fn, ms) => { made.timers.push({ fn, ms }); return made.timers.length },
    clearTimer: () => {},
  })
  await player.playTheme('lareira')
  const [, firstFade] = made.gains // [geral, ganho da primeira música]
  assert.equal(firstFade.gain.value, 1)
  assert.equal(made.timers.length, 0)

  await player.playFile({ size: 10 })
  const secondFade = made.gains[2]
  // A primeira desce a zero no tempo do cruzamento; a nova sobe de zero a um.
  assert.deepEqual(firstFade.gain.ramps, [[0, 10 + CROSSFADE_SECONDS]])
  assert.deepEqual(secondFade.gain.ramps, [[1, 10 + CROSSFADE_SECONDS]])
  assert.equal(made.sources[0].stopped, false, 'a música antiga foi cortada na hora')
  assert.equal(player.state, 'playing')
  assert.equal(made.timers.length, 1)
  assert.ok(made.timers[0].ms >= CROSSFADE_SECONDS * 1000)
  made.timers[0].fn()
  assert.equal(made.sources[0].stopped, true)

  // De volta para um tema: o arquivo some no cruzamento e a URL é liberada no fim.
  await player.playTheme('cripta')
  assert.equal(element.paused, false)
  assert.deepEqual(revoked, [])
  made.timers[1].fn()
  assert.equal(element.paused, true)
  assert.deepEqual(revoked, ['blob:faixa'])

  // Parar corta tudo na hora, inclusive o que ainda estava sumindo.
  await player.playTheme('estrada')
  player.stop()
  assert.ok(made.sources.every((source) => source.stopped))
  assert.equal(player.state, 'idle')
  player.dispose()
})

test('sem cruzamento configurado a troca é seca', async () => {
  const { Ctx, made } = fakeAudio()
  const player = createSoundtrackPlayer({ AudioContextImpl: Ctx, crossfadeSeconds: 0, setTimer: () => { throw new Error('não devia agendar') } })
  await player.playTheme('lareira')
  await player.playTheme('cripta')
  assert.equal(made.sources[0].stopped, true)
  assert.equal(made.sources[1].stopped, false)
  player.dispose()
})
