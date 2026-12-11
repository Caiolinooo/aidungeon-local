import assert from 'node:assert/strict'
import test from 'node:test'
import { levelEffect, levelUpModel, levelUpStep, pendingPoints } from '../src/components/levelUpView.js'
import { vitalView } from '../src/components/vitalView.js'
import { EFFECT_ICONS, presentHud, presentTurn } from '../src/components/turnResultView.js'

const LEVEL_CHIP = { turn: 7, effects: [{ kind: 'xp', label: '+300 XP' }, { kind: 'level', label: 'Nível 4', tone: 'good' }] }
const hud = (level, turn, points = { attribute: 0, trait: 0 }) => ({ engine: true, turn, actor: { level, points } })

// --- quando o cartão abre ---

test('acha o efeito de nível no resultado do turno', () => {
  assert.equal(levelEffect(LEVEL_CHIP).label, 'Nível 4')
  assert.equal(levelEffect({ effects: [{ kind: 'xp' }] }), null)
  assert.equal(levelEffect(null), null)
})

test('pontos sem gastar vêm da HUD', () => {
  assert.deepEqual(pendingPoints(hud(4, 7, { attribute: 2, trait: 1 })), { attribute: 2, trait: 1, total: 3 })
  assert.deepEqual(pendingPoints(hud(4, 7, 0)), { attribute: 0, trait: 0, total: 0 })
  assert.deepEqual(pendingPoints(null), { attribute: 0, trait: 0, total: 0 })
})

test('abre quando o turno trouxe o efeito e o meu nível subiu', () => {
  let step = levelUpStep(null, {}, hud(3, 6))
  assert.equal(step.open, false)
  // O resultado chega antes da HUD nova: espera.
  step = levelUpStep(step.memory, { 12: LEVEL_CHIP }, hud(3, 6))
  assert.equal(step.open, false)
  step = levelUpStep(step.memory, { 12: LEVEL_CHIP }, hud(4, 7))
  assert.equal(step.open, true)
  // O mesmo turno não abre duas vezes.
  step = levelUpStep(step.memory, { 12: LEVEL_CHIP }, hud(4, 7))
  assert.equal(step.open, false)
})

test('nível de outro jogador ou mexido no Diário não abre', () => {
  let step = levelUpStep(null, {}, hud(3, 6))
  // Mesa compartilhada: o turno de outro jogador trouxe o efeito, o meu nível ficou.
  step = levelUpStep(step.memory, { 12: LEVEL_CHIP }, hud(3, 7))
  assert.equal(step.open, false)
  // Nível posto à mão, sem turno: só acompanha.
  step = levelUpStep(step.memory, { 12: LEVEL_CHIP }, hud(5, 7))
  assert.equal(step.open, false)
  assert.equal(step.memory.level, 5)
})

test('partida aberta já com resultado antigo e sem HUD não abre', () => {
  assert.equal(levelUpStep(null, { 12: LEVEL_CHIP }, null).open, false)
  const first = levelUpStep(null, { 12: LEVEL_CHIP }, hud(4, 7))
  assert.equal(first.open, false)
  assert.equal(levelUpStep(first.memory, { 12: LEVEL_CHIP }, hud(4, 8)).open, false)
})

// --- o que o cartão mostra ---

const VIEW = {
  actor: { abilities: { str: 16, dex: 20, con: 14 } },
  attribute_names: { str: { name: 'Músculo', short: 'MUS' } },
  progress: {
    level: 4, xp: 320, next_xp: 500, title: 'Novato', points: { attribute: 2, trait: 1 },
    titles: ['Novato', 'Escudeiro'], title_chosen: true, attribute_cap: 20, attribute_step: 1,
  },
  traits: {
    categories: [{ id: 'classe', name: 'Classe', start: 1 }, { id: 'talento', name: 'Talento', start: 0 }],
    chosen: ['Guerreiro', 'Aprendiz'],
    catalog: [
      { name: 'Guerreiro', category: 'classe', excludes: ['Pacifista'] },
      { name: 'Mago', category: 'classe' },
      { name: 'Aprendiz', category: 'talento' },
      { name: 'Arquimago', category: 'talento', requires: ['Aprendiz'], powers: ['Raio'], items: [{ name: 'Cajado' }] },
      { name: 'Lenda', category: 'talento', min_level: 10 },
      { name: 'Mestre das runas', category: 'talento', requires: ['Runas'] },
      { name: 'Pacifista', category: 'talento' },
    ],
  },
}

test('atributos respeitam os pontos e o teto do mundo', () => {
  const model = levelUpModel(VIEW)
  assert.deepEqual(model.attributes.map((row) => [row.key, row.label, row.value, row.canRaise]), [
    ['str', 'MUS', 16, true], ['dex', 'DES', 20, false], ['con', 'CON', 14, true],
  ])
  assert.equal(model.canRaise, true)
  const spent = levelUpModel({ ...VIEW, progress: { ...VIEW.progress, points: { attribute: 0, trait: 0 } } })
  assert.equal(spent.attributes.some((row) => row.canRaise), false)
  assert.equal(spent.pending, false)
  assert.deepEqual(spent.traitGroups, [])
})

test('traços mostram o que está aberto e por que o resto está trancado', () => {
  const model = levelUpModel(VIEW)
  // A classe já usou a escolha grátis, mas há um ponto de traço: as duas categorias aparecem.
  assert.deepEqual(model.traitGroups.map((group) => [group.id, group.free]), [['classe', 0], ['talento', 0]])
  const talent = Object.fromEntries(model.traitGroups[1].options.map((row) => [row.name, row.locked]))
  assert.deepEqual(talent, {
    Arquimago: '',
    Lenda: 'pede nível 10',
    'Mestre das runas': 'pede antes: Runas',
    Pacifista: 'não combina com seus traços',
  })
  const arch = model.traitGroups[1].options[0]
  assert.deepEqual([arch.powers, arch.items], [['Raio'], ['Cajado']])
  assert.equal(model.pending, true)
})

test('título: automático ou um dos liberados, com o escolhido marcado', () => {
  const model = levelUpModel(VIEW)
  assert.deepEqual(model.titles.map((row) => [row.value, row.selected]), [['', false], ['Novato', true], ['Escudeiro', false]])
  const auto = levelUpModel({ ...VIEW, progress: { ...VIEW.progress, title_chosen: false, title: 'Escudeiro' } })
  assert.deepEqual(auto.titles.map((row) => row.selected), [true, false, false])
  assert.deepEqual(levelUpModel({ ...VIEW, progress: { ...VIEW.progress, titles: [] } }).titles, [])
  assert.equal(levelUpModel({ progress: null }), null)
})

// --- estados perto da morte na barra da cena ---

test('rótulo do estado: quase morto, morrendo com a contagem, caído', () => {
  assert.equal(vitalView({ state: 'near_death', state_label: 'Quase morto' }).label, 'Quase morto')
  const dying = vitalView({ state: 'dying', dying_turns: 2 })
  assert.equal(dying.label, 'Morrendo (2)')
  assert.match(dying.hint, /2 turno\(s\)/)
  assert.equal(vitalView({ state: 'down' }).label, 'Caído')
  // Backend antigo só manda `down`.
  assert.equal(vitalView({ down: true }).label, 'Caído')
  assert.equal(vitalView({ state: '', down: false }), null)
  assert.equal(vitalView(null), null)
})

test('a barra da cena recebe o rótulo do estado junto da vida', () => {
  const near = presentHud({ engine: true, actor: { hp: 2, hp_max: 20, down: false, state: 'near_death' } })
  assert.equal(near.hp.stateLabel, 'Quase morto')
  assert.equal(near.hp.down, false)
  const dying = presentHud({ engine: true, actor: { hp: 0, hp_max: 20, down: true, state: 'dying', dying_turns: 3 } })
  assert.equal(dying.hp.stateLabel, 'Morrendo (3)')
  const fine = presentHud({ engine: true, actor: { hp: 20, hp_max: 20, down: false, state: '' } })
  assert.equal(fine.hp.stateLabel, '')
  assert.equal(presentHud({ engine: true, actor: { hp: 0, hp_max: 20, down: true } }).hp.stateLabel, 'Caído')
})

test('efeitos de quase morto e estabilizado aparecem no cartão do turno', () => {
  assert.ok(EFFECT_ICONS.near_death && EFFECT_ICONS.stabilized)
  const turn = presentTurn({ effects: [
    { kind: 'near_death', tone: 'bad', label: 'Quase morto', detail: '2/20' },
    { kind: 'stabilized', tone: 'good', label: 'Estabilizado', detail: '7/20' },
  ] })
  assert.deepEqual(turn.effects.map((row) => row.label), ['Quase morto', 'Estabilizado'])
})
