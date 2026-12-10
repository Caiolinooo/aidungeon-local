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
