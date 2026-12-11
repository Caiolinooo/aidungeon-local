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

// O que GET /sim manda: o motor já disse o que dá para usar agora.
const VIEW = {
  actor: { name: 'Caio' },
  items: [
    { name: 'Poção de cura', qty: 2, slot: '', equipped: '', description: 'Cura 2d4+2', use_as: 'action', usable: true, usable_reason: '' },
    { name: 'Espada longa', qty: 1, slot: 'arma', equipped: 'arma', use_as: 'equipment', usable: false, usable_reason: 'Está equipado.' },
    { name: 'Escudo', qty: 1, slot: 'escudo', equipped: '', use_as: 'equipment', usable: false, usable_reason: 'É de equipar, não de usar.' },
    { name: 'Tocha', qty: 1, slot: '', equipped: '', use_as: 'action', usable: true, usable_reason: '' },
    { name: 'Corda', qty: 0, slot: '', use_as: 'action', usable: false, usable_reason: 'Acabou.' },
  ],
  traits: {
    powers: [
      { name: 'Chamado da maré', description: 'Cura aliados', ready_in: 0, usable: true, usable_reason: '' },
      { name: 'Sumir na multidão', ready_in: 3, usable: false, usable_reason: 'Recarrega em 3 turnos' },
      { name: 'Raio', description: 'Dano elétrico', ready_in: 0, usable: false, usable_reason: 'Falta Mana' },
    ],
  },
}

test('atalhos: itens de ação e poderes; equipamento fica de fora', () => {
  const chips = usableChips(VIEW)
  assert.deepEqual(chips.map((chip) => chip.label), ['Poção de cura ×2', 'Tocha', 'Corda', 'Chamado da maré', 'Sumir na multidão', 'Raio'])
  assert.deepEqual(chips.map((chip) => chip.kind), ['item', 'item', 'item', 'power', 'power', 'power'])
  assert.equal(chips[0].text, 'Uso Poção de cura')
  assert.equal(chips[3].text, 'Uso Chamado da maré')
  assert.equal(chips[0].hint, 'Cura 2d4+2')
  assert.equal(chips[1].hint, 'Usar Tocha')
})

test('quem diz se dá para usar agora é o servidor, com o motivo', () => {
  const byName = Object.fromEntries(usableChips(VIEW).map((chip) => [chip.name, chip]))
  assert.equal(byName['Poção de cura'].ready, true)
  assert.deepEqual([byName.Corda.ready, byName.Corda.hint], [false, 'Acabou.'])
  assert.equal(byName['Chamado da maré'].ready, true)
  assert.deepEqual([byName['Sumir na multidão'].ready, byName['Sumir na multidão'].hint], [false, 'Recarrega em 3 turnos'])
  // Sem recarga e mesmo assim desligado: o navegador não refaz a conta.
  assert.deepEqual([byName.Raio.ready, byName.Raio.hint], [false, 'Falta Mana'])
  const dead = usableChips({
    actor: {},
    items: [{ name: 'Poção de cura', qty: 1, use_as: 'action', usable: false, usable_reason: 'Seu personagem morreu.' }],
  })
  assert.deepEqual([dead[0].ready, dead[0].hint], [false, 'Seu personagem morreu.'])
})

test('resposta sem a decisão do servidor não vira atalho ligado', () => {
  // Servidor antigo: item sem `use_as` não aparece; poder sem `usable` fica desligado.
  const old = usableChips({
    actor: {},
    items: [{ name: 'Tocha', qty: 1, slot: '', equipped: '' }],
    traits: { powers: [{ name: 'Raio', ready_in: 0 }] },
  })
  assert.deepEqual(old.map((chip) => [chip.name, chip.ready, chip.hint]), [['Raio', false, 'Não dá para usar agora']])
})

test('sem personagem no motor não há atalhos', () => {
  assert.deepEqual(usableChips({ actor: null, items: VIEW.items }), [])
  assert.deepEqual(usableChips(null), [])
  assert.equal(useText('  '), '')
})
