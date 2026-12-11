import test from 'node:test'
import assert from 'node:assert/strict'
import {
  loadAuto, normalizeAuto, resolveSceneTheme, saveAuto, sceneMood, themeForScene,
} from '../src/components/soundtrack/sceneTheme.js'
import { DEFAULT_THEME, THEMES } from '../src/components/soundtrack/soundtrackMusic.js'

const IDS = THEMES.map((theme) => theme.id)
const scene = (kind) => ({ environment: { place_kind: kind } })

function memoryStore() {
  const data = new Map()
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
  }
}

test('inimigos na barra da cena: combate vence o tipo de lugar', () => {
  const hud = { foes: [{ name: 'Raptor', hp: 6, hp_max: 8 }] }
  assert.equal(sceneMood({ hud, scene: scene('comida_bebida') }), 'combat')
  assert.equal(themeForScene({ hud, scene: scene('comida_bebida') }, IDS), 'cripta')
  // Tema de batalha, quando existir, tem preferência.
  assert.equal(themeForScene({ hud }, [...IDS, 'batalha']), 'batalha')
})

test('inimigo caído não conta como combate; aventura encerrada não muda a trilha', () => {
  assert.equal(sceneMood({ hud: { foes: [{ name: 'Raptor', hp: 0 }] }, scene: scene('ermo') }), 'travel')
  assert.equal(sceneMood({ hud: { foes: [{ name: 'Raptor', hp: 3 }], ended: { result: 'defeat' } } }), '')
})

test('fora de combate o tipo de lugar escolhe o tema', () => {
  assert.equal(themeForScene({ scene: scene('comida_bebida') }, IDS), 'lareira')
  assert.equal(themeForScene({ scene: scene('moradia') }, IDS), 'lareira')
  assert.equal(themeForScene({ scene: scene('ermo') }, IDS), 'estrada')
  assert.equal(themeForScene({ scene: scene('transporte') }, IDS), 'estrada')
  assert.equal(themeForScene({ scene: scene('perigo') }, IDS), 'cripta')
})

test('lugar desconhecido, cena sem ambiente ou tema ausente: não mexe', () => {
  assert.equal(themeForScene({ scene: scene('outro') }, IDS), '')
  assert.equal(themeForScene({ scene: { environment: null } }, IDS), '')
  assert.equal(themeForScene({}, IDS), '')
  assert.equal(themeForScene({ scene: scene('ermo') }, ['lareira']), '')
})

test('todo tema escolhido pela cena existe na trilha', () => {
  for (const kind of ['perigo', 'comida_bebida', 'moradia', 'culto', 'trabalho', 'comercio',
    'encontro', 'poder', 'seguranca', 'transporte', 'ermo']) {
    assert.ok(IDS.includes(themeForScene({ scene: scene(kind) }, IDS)), kind)
  }
})

test('a cena troca o tema enquanto o jogador não escolheu um', () => {
  const first = resolveSceneTheme({
    prefs: { theme: DEFAULT_THEME }, auto: null, desired: 'cripta', defaultTheme: DEFAULT_THEME,
  })
  assert.deepEqual(first, { auto: { applied: 'cripta', manual: false }, theme: 'cripta' })
  const next = resolveSceneTheme({
    prefs: { theme: 'cripta' }, auto: first.auto, desired: 'estrada', defaultTheme: DEFAULT_THEME,
  })
  assert.deepEqual(next, { auto: { applied: 'estrada', manual: false }, theme: 'estrada' })
  // Mesmo tema: marca, mas não regrava (o controle não reinicia a música).
  const same = resolveSceneTheme({
    prefs: { theme: 'estrada' }, auto: next.auto, desired: 'estrada', defaultTheme: DEFAULT_THEME,
  })
  assert.equal(same.theme, '')
})

test('escolha manual no painel fica: a cena não troca mais', () => {
  const picked = resolveSceneTheme({
    prefs: { theme: 'lareira' }, auto: { applied: 'cripta', manual: false }, desired: 'estrada', defaultTheme: DEFAULT_THEME,
  })
  assert.deepEqual(picked, { auto: { applied: 'cripta', manual: true }, theme: '' })
  const later = resolveSceneTheme({
    prefs: { theme: 'lareira' }, auto: picked.auto, desired: 'cripta', defaultTheme: DEFAULT_THEME,
  })
  assert.equal(later.theme, '')
  assert.equal(later.auto.manual, true)
})

test('tema escolhido antes (na leitura cinematográfica) ou arquivo do jogador contam como manual', () => {
  const earlier = resolveSceneTheme({
    prefs: { theme: 'estrada' }, auto: null, desired: 'cripta', defaultTheme: DEFAULT_THEME,
  })
  assert.deepEqual(earlier, { auto: { applied: '', manual: true }, theme: '' })
  const file = resolveSceneTheme({
    prefs: { theme: 'arquivo' }, auto: { applied: 'cripta', manual: false }, desired: 'estrada', defaultTheme: DEFAULT_THEME,
  })
  assert.equal(file.auto.manual, true)
  assert.equal(file.theme, '')
})

test('"seguir a cena" volta ao automático a partir do tema atual', () => {
  const back = resolveSceneTheme({
    prefs: { theme: 'lareira' }, auto: { applied: 'lareira', manual: false }, desired: 'cripta', defaultTheme: DEFAULT_THEME,
  })
  assert.deepEqual(back, { auto: { applied: 'cripta', manual: false }, theme: 'cripta' })
})

test('a marca fica no navegador, por campanha', () => {
  const store = memoryStore()
  assert.deepEqual(loadAuto('c1', store), { applied: '', manual: false })
  saveAuto('c1', { applied: 'cripta', manual: true }, store)
  assert.deepEqual(loadAuto('c1', store), { applied: 'cripta', manual: true })
  assert.deepEqual(loadAuto('c2', store), { applied: '', manual: false })
  assert.deepEqual(normalizeAuto({ applied: 7, manual: 'sim' }), { applied: '', manual: false })
  assert.deepEqual(loadAuto('c1', null), { applied: '', manual: false })
})
