import assert from 'node:assert/strict'
import test from 'node:test'

import { updateView } from '../src/components/drawer/worldUpdate.js'

test('sem atualização não há cartão', () => {
  assert.equal(updateView(null), null)
  assert.equal(updateView({ available: false, source: { kind: 'scenario' } }), null)
  assert.equal(updateView({ available: true, source: null }), null)
})

test('publicação mostra o número da versão e agrupa por seção', () => {
  const view = updateView({
    available: true,
    source: { kind: 'publication', version: 3, current_version: 1 },
    added: [
      { section: 'items', label: 'Itens', name: 'Lanterna' },
      { section: 'items', label: 'Itens', name: 'Corda' },
      { section: 'quests', label: 'Missões', name: 'A dívida' },
    ],
    changed: [{ section: 'narrator', label: 'Instruções ao narrador', name: '' }],
    removed: [],
    keeps: ['2 missões continuam com o progresso de agora.'],
  })
  assert.equal(view.title, 'Versão 3 do mundo disponível (este save está na 1)')
  assert.equal(view.button, 'Atualizar para a versão 3')
  assert.deepEqual(view.groups, [
    { key: 'added', title: 'Entra', lines: ['Itens: Lanterna, Corda', 'Missões: A dívida'] },
    { key: 'changed', title: 'Muda', lines: ['Instruções ao narrador'] },
  ])
  assert.deepEqual(view.keeps, ['2 missões continuam com o progresso de agora.'])
})

test('cenário sem versão usa o texto do mundo atual', () => {
  const view = updateView({ available: true, source: { kind: 'scenario', version: null }, added: [], changed: [], removed: [] })
  assert.equal(view.button, 'Atualizar para o mundo atual')
  assert.equal(view.title, 'O mundo de origem mudou desde que este save começou')
})
