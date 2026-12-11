import test from 'node:test'
import assert from 'node:assert/strict'
import { cardVitals } from '../src/components/avatar/castCards.js'

const HUD = {
  actor: { name: 'Caio', hp: 12, hp_max: 12 },
  party: [{ name: 'Vora', hp: 2, hp_max: 10 }],
  foes: [{ name: 'Raptor', hp: 6, hp_max: 8 }],
}

test('jogador usa a vida do ator', () => {
  assert.deepEqual(cardVitals({ id: 'p1', title: 'Caio' }, HUD, 'p1'), { hp: 12, max: 12, pct: 1, tone: 'good' })
})

test('grupo pelo nome antes da vírgula, vida baixa', () => {
  assert.equal(cardVitals({ id: 'n1', title: 'Vora, a Caçadora' }, HUD, 'p1').tone, 'low')
})

test('inimigo fica com tom de inimigo', () => {
  assert.equal(cardVitals({ id: 'n2', title: 'raptor' }, HUD, 'p1').tone, 'foe')
})

test('sem vida conhecida não há barra', () => {
  assert.equal(cardVitals({ id: 'n3', title: 'Kaelen' }, HUD, 'p1'), null)
  assert.equal(cardVitals({ id: 'p1', title: 'Caio' }, { actor: { hp: null, hp_max: null } }, 'p1'), null)
  assert.equal(cardVitals({ id: 'p1', title: 'Caio' }, null, 'p1'), null)
})

test('dano e cura entre duas leituras da vida', async () => {
  const { vitalsChange, vitalsChangeText } = await import('../src/components/avatar/castCards.js')
  assert.deepEqual(vitalsChange({ hp: 12 }, { hp: 9 }), { kind: 'damage', amount: 3, label: '-3' })
  assert.deepEqual(vitalsChange({ hp: 2, max: 10 }, { hp: 7, max: 10 }), { kind: 'heal', amount: 5, label: '+5' })
  assert.equal(vitalsChangeText('Vora, a Caçadora', vitalsChange({ hp: 12 }, { hp: 9 })), 'Vora perdeu 3 de vida')
  assert.equal(vitalsChangeText('Caio', vitalsChange({ hp: 1 }, { hp: 4 })), 'Caio recuperou 3 de vida')
})

test('sem leitura anterior, sem vida conhecida ou sem mudança não há aviso', async () => {
  const { vitalsChange, vitalsChangeText } = await import('../src/components/avatar/castCards.js')
  assert.equal(vitalsChange(null, { hp: 9 }), null)
  assert.equal(vitalsChange({ hp: 9 }, null), null)
  assert.equal(vitalsChange({ hp: 9 }, { hp: 9 }), null)
  assert.equal(vitalsChange({ hp: 'x' }, { hp: 9 }), null)
  assert.equal(vitalsChangeText('Caio', null), '')
})

test('a vida lida do painel alimenta o aviso do cartão', async () => {
  const { vitalsChange } = await import('../src/components/avatar/castCards.js')
  const card = { id: 'n2', title: 'Raptor' }
  const before = cardVitals(card, HUD, 'p1')
  const after = cardVitals(card, { ...HUD, foes: [{ name: 'Raptor', hp: 1, hp_max: 8 }] }, 'p1')
  assert.equal(vitalsChange(before, after).label, '-5')
})

test('cartão mostra quase morto, morrendo e caído de você e do grupo, nunca do inimigo', async () => {
  const { cardVitalState } = await import('../src/components/avatar/castCards.js')
  const hud = {
    actor: { name: 'Caio', hp: 0, hp_max: 12, state: 'dying', dying_turns: 2 },
    party: [{ name: 'Vora', hp: 1, hp_max: 10, state: 'near_death' }, { name: 'Bento', hp: 0, hp_max: 8, down: true }],
    foes: [{ name: 'Raptor', hp: 0, hp_max: 8, state: 'down' }],
  }
  assert.equal(cardVitalState({ id: 'p1', title: 'Caio' }, hud, 'p1').label, 'Morrendo (2)')
  assert.equal(cardVitalState({ id: 'n1', title: 'Vora, a Caçadora' }, hud, 'p1').label, 'Quase morto')
  assert.equal(cardVitalState({ id: 'n4', title: 'Bento' }, hud, 'p1').label, 'Caído')
  assert.equal(cardVitalState({ id: 'n2', title: 'Raptor' }, hud, 'p1'), null)
  assert.equal(cardVitalState({ id: 'p1', title: 'Caio' }, { actor: { hp: 12, hp_max: 12 } }, 'p1'), null)
  assert.equal(cardVitalState({ id: 'p1', title: 'Caio' }, null, 'p1'), null)
})
