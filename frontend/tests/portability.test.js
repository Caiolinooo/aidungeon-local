import assert from 'node:assert/strict'
import test from 'node:test'
import { importSummary } from '../src/api/portability.js'

test('resumo do ZIP do AI Dungeon mantém os números de antes', () => {
  const s = importSummary({ adventure_id: 'a1', title: 'Clássica', actions_imported: 3,
    cards_imported: 2, memories_imported: 1, warnings: ['x'] })
  assert.equal(s.adventureId, 'a1')
  assert.deepEqual(s.stats, [['ações', 3], ['fichas', 2], ['memórias', 1]])
  assert.deepEqual(s.warnings, ['x'])
})

test('resumo do pacote nativo explica o que ficou de fora', () => {
  const s = importSummary({ native: true, id: 'b2', title: 'Cais',
    counts: { actions: 5, story_cards: 4, npc_memories: 2, image_files: 1 },
    warnings: ['1 mod(s) não existem nesta instalação'],
    omitted: [{ kind: 'voice', card: 'Luz', reason: 'private_identity' },
      { kind: 'image', reason: 'novo_motivo' }] })
  assert.equal(s.adventureId, 'b2')
  assert.deepEqual(s.stats.map(([, v]) => v), [5, 4, 2, 1])
  assert.equal(s.warnings.length, 3)
  assert.match(s.warnings[1], /Voz \(Luz\) ficou fora: pessoa real/)
  assert.match(s.warnings[2], /novo_motivo/)
})

test('backup com várias aventuras usa a lista, não o resumo único', () => {
  assert.equal(importSummary({ multi: true, results: [] }), null)
  assert.equal(importSummary(null), null)
})
