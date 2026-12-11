import test from 'node:test'
import assert from 'node:assert/strict'
import {
  choiceFill, choiceTypeLabel, usableChips, usableChoices, useText,
} from '../src/components/composerView.js'

test('sugestão tocada preenche o campo com tipo e texto, sem enviar', () => {
  assert.deepEqual(choiceFill({ type: 'say', text: '  Pergunto   pelo mapa. ' }), { type: 'say', text: 'Pergunto pelo mapa.' })
  assert.equal(choiceFill({ type: 'continue', text: 'x' }), null)
  assert.equal(choiceFill({ type: 'do', text: '   ' }), null)
  assert.equal(choiceFill(null), null)
})

test('rótulo do tipo usa a aba do compositor quando existe', () => {
  assert.equal(choiceTypeLabel('do'), 'Ação')
  assert.equal(choiceTypeLabel('say', [{ id: 'say', label: 'Negociar' }]), 'Negociar')
  assert.equal(choiceTypeLabel('story', [{ type: 'story', label: 'Cena' }]), 'Cena')
  assert.equal(choiceTypeLabel('outro'), '')
})

test('resposta de /choices: só o que dá para pôr no campo', () => {
  const rows = usableChoices({ choices: [{ type: 'do', text: 'Abro a porta' }, { type: 'x', text: 'y' }, null] })
  assert.deepEqual(rows, [{ type: 'do', text: 'Abro a porta' }])
  assert.deepEqual(usableChoices({ choices: [] }), [])
  assert.deepEqual(usableChoices(null), [])
})

const VIEW = {
  actor: { name: 'Caio' },
  items: [
    { name: 'Poção de cura', qty: 2, slot: '', equipped: '', description: 'Cura 2d4+2' },
    { name: 'Espada longa', qty: 1, slot: 'arma', equipped: 'arma' },
    { name: 'Escudo', qty: 1, slot: 'escudo', equipped: '' },
    { name: 'Tocha', qty: 1, slot: '', equipped: '' },
    { name: 'Corda', qty: 0, slot: '' },
  ],
  traits: {
    powers: [
      { name: 'Chamado da maré', description: 'Cura aliados', ready_in: 0 },
      { name: 'Sumir na multidão', ready_in: 3 },
    ],
  },
}

test('atalhos: consumíveis da mochila e poderes; equipamento fica de fora', () => {
  const chips = usableChips(VIEW)
  assert.deepEqual(chips.map((chip) => chip.label), ['Poção de cura ×2', 'Tocha', 'Chamado da maré', 'Sumir na multidão'])
  assert.deepEqual(chips.map((chip) => chip.kind), ['item', 'item', 'power', 'power'])
  assert.equal(chips[0].text, 'Uso Poção de cura')
  assert.equal(chips[2].text, 'Uso Chamado da maré')
  assert.equal(chips[0].hint, 'Cura 2d4+2')
})

test('poder em recarga aparece desligado, com o tempo que falta', () => {
  const [, , ready, waiting] = usableChips(VIEW)
  assert.equal(ready.ready, true)
  assert.equal(waiting.ready, false)
  assert.equal(waiting.hint, 'Recarrega em 3 turnos')
  assert.equal(usableChips({ actor: {}, traits: { powers: [{ name: 'Raio', ready_in: 1 }] } })[0].hint, 'Recarrega em 1 turno')
})

test('sem personagem no motor não há atalhos', () => {
  assert.deepEqual(usableChips({ actor: null, items: VIEW.items }), [])
  assert.deepEqual(usableChips(null), [])
  assert.equal(useText('  '), '')
})
