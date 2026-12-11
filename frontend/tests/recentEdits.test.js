import assert from 'node:assert/strict'
import test from 'node:test'

import { ago, editRows } from '../src/components/drawer/recentEdits.js'

const NOW = Date.parse('2026-12-11T12:00:00.000Z')

test('tempo relativo em português', () => {
  assert.equal(ago('2026-12-11T11:59:50.000Z', NOW), 'agora')
  assert.equal(ago('2026-12-11T11:55:00.000Z', NOW), 'há 5 min')
  assert.equal(ago('2026-12-11T09:00:00.000Z', NOW), 'há 3 h')
  assert.equal(ago('2026-12-10T10:00:00.000Z', NOW), 'há 1 dia')
  assert.equal(ago('nada', NOW), '')
})

test('linhas dizem o que dá para desfazer e por que não', () => {
  const rows = editRows([
    { id: 'a', label: 'Card alterado: Ferreiro', actor: 'caio', fields: ['texto', 'voz'], created_at: '2026-12-11T11:55:00.000Z', can_undo: true },
    { id: 'b', label: 'Missão criada: Sino', actor: '', fields: [], created_at: '2026-12-11T09:00:00.000Z', can_undo: false, blocked: 'Este registro mudou de novo.' },
    { id: 'c', label: '', created_at: '2026-12-11T09:00:00.000Z', undone_at: '2026-12-11T10:00:00.000Z', can_undo: false },
  ], NOW)
  assert.deepEqual(rows[0], { id: 'a', label: 'Card alterado: Ferreiro', detail: 'há 5 min · caio · texto, voz', state: 'open', hint: '' })
  assert.equal(rows[1].state, 'blocked')
  assert.equal(rows[1].hint, 'Este registro mudou de novo.')
  assert.deepEqual(rows[2], { id: 'c', label: 'Edição', detail: 'há 3 h', state: 'undone', hint: 'Desfeita' })
  assert.deepEqual(editRows(null), [])
})
