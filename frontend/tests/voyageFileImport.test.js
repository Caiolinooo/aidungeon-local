import assert from 'node:assert/strict'
import test from 'node:test'
import { MAX_FILE_BYTES, parseWorldFile, preservedRows, skippedRows } from '../src/components/voyageFileImport.js'

test('arquivo local: JSON válido vira documento; erro de sintaxe e tamanho são explicados', () => {
  assert.deepEqual(parseWorldFile('{"world":{"title":"Ilha"}}').document, { world: { title: 'Ilha' } })
  assert.match(parseWorldFile('{nope').error, /JSON inválido/)
  assert.match(parseWorldFile('[1]').error, /objeto JSON/)
  assert.match(parseWorldFile('{}', MAX_FILE_BYTES + 1).error, /16 MB/)
})

test('relatório: rótulos legíveis para o que entra e o que fica de fora', () => {
  const report = { preserved: { 'story_cards.character': 2, quests: 1, zero: 0, novo: 3 }, skipped: { MusicCue: 1 } }
  assert.deepEqual(preservedRows(report).map(r => [r.label, r.n]),
    [['Personagens (NPCs)', 2], ['Missões', 1], ['novo', 3]])
  assert.deepEqual(skippedRows(report), [{ key: 'MusicCue', label: 'MusicCue', n: 1 }])
  assert.deepEqual(preservedRows(null), [])
})
