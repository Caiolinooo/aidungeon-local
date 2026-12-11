import test from 'node:test'
import assert from 'node:assert/strict'

import {
  flatResults, groupResults, isSearchShortcut, moveIndex, resultHint, resultTarget,
} from '../src/components/globalSearch.js'

const results = [
  { kind: 'mod', id: 'm1', title: 'Clima' },
  { kind: 'adventure', id: 'a1', title: 'Farol' },
  { kind: 'publication', id: 'p1', title: 'Farol do Norte', owner: 'ana' },
  { kind: 'adventure', id: 'a2', title: 'Faróis' },
  { kind: 'scenario', id: 's1', title: 'Costa', description: 'Um farol apagado.' },
  { kind: 'outro', id: 'z', title: 'ignorado' },
  { kind: 'mod', title: 'sem id' },
]

test('resultados em grupos fixos, com índice corrido para o teclado', () => {
  const groups = groupResults(results)
  assert.deepEqual(groups.map((g) => g.label), ['Minhas aventuras', 'Mundos', 'Publicações', 'Mods'])
  assert.deepEqual(flatResults(groups).map((r) => [r.id, r.index]), [['a1', 0], ['a2', 1], ['s1', 2], ['p1', 3], ['m1', 4]])
  assert.deepEqual(groupResults([]), [])
  assert.deepEqual(groupResults(null), [])
})

test('setas dão a volta na lista', () => {
  assert.equal(moveIndex(-1, 1, 5), 0)
  assert.equal(moveIndex(-1, -1, 5), 4)
  assert.equal(moveIndex(4, 1, 5), 0)
  assert.equal(moveIndex(0, -1, 5), 4)
  assert.equal(moveIndex(2, 1, 5), 3)
  assert.equal(moveIndex(0, 1, 0), -1)
})

test('cada resultado abre no lugar certo', () => {
  assert.equal(resultTarget({ kind: 'adventure', id: 'a1' }), '/play/a1')
  assert.equal(resultTarget({ kind: 'scenario', id: 's1' }), '/?scenario=s1')
  assert.equal(resultTarget({ kind: 'publication', id: 'p 1' }), '/?publication=p%201')
  assert.equal(resultTarget({ kind: 'mod', id: 'm1' }), '/catalog/mods?mod=m1')
  assert.equal(resultTarget({ kind: 'mod' }), '/')
})

test('atalho é Ctrl+K ou ⌘K, sem Shift nem Alt', () => {
  assert.equal(isSearchShortcut({ ctrlKey: true, key: 'k' }), true)
  assert.equal(isSearchShortcut({ metaKey: true, key: 'K' }), true)
  assert.equal(isSearchShortcut({ ctrlKey: true, shiftKey: true, key: 'k' }), false)
  assert.equal(isSearchShortcut({ key: 'k' }), false)
  assert.equal(isSearchShortcut({ ctrlKey: true, key: 'j' }), false)
})

test('linha de apoio: descrição, senão o dono quando não é você', () => {
  assert.equal(resultHint({ description: ' Um farol. ', owner: 'ana' }, 'eu'), 'Um farol.')
  assert.equal(resultHint({ owner: 'ana' }, 'eu'), 'de ana')
  assert.equal(resultHint({ owner: 'eu' }, 'eu'), '')
  assert.equal(resultHint({}, 'eu'), '')
})
