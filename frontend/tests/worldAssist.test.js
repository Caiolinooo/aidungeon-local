import assert from 'node:assert/strict'
import test from 'node:test'

import { entryRows, historyOf, proposalView, saveProposalView } from '../src/components/worldAssist.js'

test('history keeps only the last spoken turns', () => {
  const messages = [{ role: 'system', content: 'x' }, { role: 'user', content: '  ' }]
  for (let i = 0; i < 6; i += 1) {
    messages.push({ role: 'user', content: ` pedido ${i} `, proposal: { patch: [] } }, { role: 'assistant', content: `resposta ${i}` })
  }
  const history = historyOf(messages)
  assert.equal(history.length, 8)
  assert.deepEqual(history[0], { role: 'user', content: 'pedido 2' })
  assert.deepEqual(history[7], { role: 'assistant', content: 'resposta 5' })
  assert.deepEqual(historyOf(null), [])
})

test('a valid proposal shows each change and can be applied', () => {
  const view = proposalView({
    reply: 'Feito.',
    patch: [{ op: 'replace' }, { op: 'add' }, { op: 'remove' }],
    summary: [
      { op: 'replace', path: '/items/0/description', text: 'Itens › Amuleto: muda description', before: 'Concha.', after: 'Rachado.' },
      { op: 'add', path: '/items/-', text: 'Itens: adiciona “Lanterna”', before: null, after: { name: 'Lanterna' } },
      { op: 'remove', path: '/items/1', text: 'Itens: remove “Carta”', before: { name: 'Carta', text: 'a'.repeat(400) }, after: null },
    ],
    validation: { ok: true, errors: [], warnings: ['items[0]: sem valor'] },
  })
  assert.equal(view.canApply, true)
  assert.deepEqual(view.lines.map((line) => `${line.mark} ${line.text}`), [
    '~ Itens › Amuleto: muda description', '+ Itens: adiciona “Lanterna”', '− Itens: remove “Carta”',
  ])
  assert.deepEqual([view.lines[0].before, view.lines[0].after], ['Concha.', 'Rachado.'])
  assert.equal(view.lines[1].after, '{"name":"Lanterna"}')
  assert.equal(view.lines[2].after, '')
  assert.equal(view.lines[2].before.length, 160)
  assert.deepEqual(view.warnings, ['items[0]: sem valor'])
})

test('an invalid or empty proposal cannot be applied', () => {
  const bad = proposalView({ reply: '', patch: [{ op: 'replace' }], summary: [], validation: { ok: false, errors: ['narrator: precisa ser texto'] } })
  assert.equal(bad.canApply, false)
  assert.deepEqual(bad.errors, ['narrator: precisa ser texto'])
  const answer = proposalView({ reply: 'O mundo tem dois itens.', patch: [], summary: [], validation: { ok: false, errors: ['Não há mudança.'] } })
  assert.equal(answer.canApply, false)
  assert.equal(answer.empty, true)
  assert.equal(proposalView(null), null)
})

test('applied changes say which one can still be undone', () => {
  const rows = entryRows([
    { id: 'b', request: 'Neve', summary: ['Instruções ao narrador: troca o conteúdo'], can_undo: true, undone_at: null },
    { id: 'a', request: '', summary: ['Itens: remove “Carta”'], can_undo: false, undone_at: null },
    { id: 'z', request: 'Velho', summary: [], can_undo: false, undone_at: '2026-01-01' },
  ])
  assert.deepEqual(rows.map((row) => row.state), ['open', 'locked', 'undone'])
  assert.equal(rows[1].title, 'Itens: remove “Carta”')
  assert.equal(rows[1].hint, 'O mundo mudou depois dela.')
  assert.deepEqual(entryRows(undefined), [])
})

test('the in-game proposal confirms only what was understood', () => {
  const view = saveProposalView({
    reply: 'Posso fazer isso.',
    changes: [
      { kind: 'card', label: 'Ferreiro', text: 'Ferreiro: estado dead → alive', change: { kind: 'card', card_id: 'c1' } },
      { kind: 'card', label: 'Ninguém', error: 'Não achei um card chamado “Ninguém”.', change: { kind: 'card' } },
    ],
  })
  assert.deepEqual(view.rows.map((row) => [row.ok, row.text]), [
    [true, 'Ferreiro: estado dead → alive'], [false, 'Não achei um card chamado “Ninguém”.'],
  ])
  assert.deepEqual(view.changes, [{ kind: 'card', card_id: 'c1' }])
  assert.equal(view.canApply, true)
  // Cada linha diz onde mexe: mundo, missão, mapa.
  const tags = saveProposalView({ changes: [
    { kind: 'world', text: 'Itens: adiciona “Lanterna”', change: {} }, { kind: 'quest', text: 'Missão nova', change: {} },
    { kind: 'place', text: 'Local novo: Farol', change: {} }, { kind: 'route', text: 'Rota nova', change: {} },
    { kind: 'actor', text: 'Marina: ouro 20 → 70', change: {} }, { kind: '', error: 'Mudança em formato que não conheço.' },
  ] }).rows.map((row) => row.tag)
  assert.deepEqual(tags, ['Mundo', 'Missão', 'Mapa', 'Mapa', 'Ficha', ''])
  assert.equal(saveProposalView({ changes: [{ error: 'x' }] }).canApply, false)
})
