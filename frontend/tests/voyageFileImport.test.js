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

test('relatório por seção e gatilhos: quantos entraram e por que os outros ficaram', async () => {
  const { sectionRows, triggerRows, sizeLine } = await import('../src/components/voyageFileImport.js')
  const report = {
    sections: [{ key: 'triggers', found: 7, kept: 5, dropped: 2 }, { key: 'MusicCue', found: 1, kept: 0, dropped: 1 }],
    dropped_triggers: [{ id: 't1', name: 'Hora', reason: 'condição sem equivalente: time-of-day' }],
    partial_triggers: [{ id: 't2', name: 'Sino', dropped: ['music-track-set'] }],
    size: { chars: 250000, limit: 1000000 },
  }
  assert.deepEqual(sectionRows(report), [
    { key: 'triggers', label: 'Gatilhos', found: 7, kept: 5, dropped: 2 },
    { key: 'MusicCue', label: 'MusicCue', found: 1, kept: 0, dropped: 1 },
  ])
  assert.deepEqual(triggerRows(report), {
    dropped: [{ key: 't1', label: 'Hora: condição sem equivalente: time-of-day' }],
    partial: [{ key: 't2', label: 'Sino: sem music-track-set' }],
  })
  assert.equal(sizeLine(report), 'O mundo ocupa 25% do limite de gravação.')
  assert.deepEqual(sectionRows(null), [])
  assert.deepEqual(triggerRows({}), { dropped: [], partial: [] })
  assert.equal(sizeLine({}), '')
})

test('exportação V38: resumo diz o que mudou e o que não tem lugar no formato', async () => {
  const { exportSummary, fileSlug, EXPORT_INCLUDES, EXPORT_EXCLUDES } = await import('../src/components/voyageFileImport.js')
  assert.deepEqual(exportSummary({ mode: 'overlay', changed: [], added: [], removed: [], sections: [], not_exported: [], notes: [] }),
    ['Nada foi editado: o arquivo saiu igual ao de origem.'])
  assert.deepEqual(exportSummary({
    mode: 'overlay',
    changed: [{ id: 'a', kind: 'NPC' }, { id: 'b', kind: 'NPC' }, { id: 't', kind: 'TriggerDefinition' }],
    added: [{ id: 'n', kind: 'ItemDefinition' }], removed: [{ id: 'r', kind: 'Quest' }],
    sections: [], not_exported: ['shops', 'map'], notes: ['Gatilho X: efeito sem forma no V38.'],
  }), [
    'Suas edições foram aplicadas sobre o arquivo de origem; o resto saiu igual.',
    'Alterados: 2 personagem, 1 gatilho.', 'Novos: 1 item.', 'Removidos: 1 missão.',
    'Sem lugar no V38, ficou de fora: shops, Mapa: rotas e ponto de partida.',
    'Gatilho X: efeito sem forma no V38.',
  ])
  assert.equal(exportSummary({ mode: 'native' })[0], 'Mundo criado aqui: saiu um documento V38 completo.')
  assert.deepEqual(exportSummary(null), [])
  assert.equal(fileSlug('Costa do Farol: Névoa!'), 'costa-do-farol-nevoa')
  assert.equal(fileSlug('', 'cenario'), 'cenario')
  assert.match(EXPORT_INCLUDES, /gatilhos/)
  assert.match(EXPORT_EXCLUDES, /lojas/)
})
