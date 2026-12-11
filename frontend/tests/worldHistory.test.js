import assert from 'node:assert/strict'
import test from 'node:test'
import { CONFLICT_TEXT, diffLines, isSaveConflict, revisionLabel } from '../src/components/worldHistory.js'

test('conflito de gravação: 412 vira o aviso amigável, outros erros não', () => {
  assert.equal(isSaveConflict({ status: 412, code: 'world_conflict' }), true)
  assert.equal(isSaveConflict({ status: 0, code: 'world_conflict' }), true)
  assert.equal(isSaveConflict({ status: 422, code: 'invalid_world' }), false)
  assert.equal(isSaveConflict(null), false)
  assert.match(CONFLICT_TEXT, /Alguém salvou antes de você/)
})

test('histórico: rótulo da revisão e resumo do que mudou', () => {
  const label = revisionLabel({ seq: 4, created_at: '2026-12-11T12:00:00Z', author: 'ana', restored_from: 'abc' })
  assert.match(label, /^#4 · /)
  assert.match(label, / · ana · restaurada$/)
  assert.equal(revisionLabel({ seq: 1, created_at: 'ontem', author: '' }), '#1 · ontem')
  assert.equal(revisionLabel(null), '')

  assert.deepEqual(diffLines({ same: true, fields: [], sections: {} }), ['Nada mudou.'])
  assert.deepEqual(diffLines({
    same: false, fields: ['title', 'tags'],
    sections: {
      story_cards: { added: ['Ana'], removed: [], changed: ['Tito'], counts: { added: 1, removed: 0, changed: 1 } },
      'world.items': { added: ['a', 'b', 'c', 'd'], removed: [], changed: [], counts: { added: 6, removed: 0, changed: 0 } },
      'world.narrator': { counts: { changed: 1 } },
      'world.shops': { counts: { removed: 1 } },
    },
  }), [
    'Mudou: título, tags.',
    'Fichas: novos: Ana; alterados: Tito.',
    'Itens: novos: a, b, c, d e mais 2.',
    'Estilo do narrador: alterado.',
    'shops: removido.',
  ])
  assert.deepEqual(diffLines(null), [])
})
