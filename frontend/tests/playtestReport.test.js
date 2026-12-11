import assert from 'node:assert/strict'
import test from 'node:test'

import { reportView, runState, scriptLines } from '../src/components/playtestReport.js'

test('estado do teste automático', () => {
  assert.equal(runState(null), 'idle')
  assert.equal(runState({ status: 'pending' }), 'running')
  assert.equal(runState({ status: 'running' }), 'running')
  assert.equal(runState({ status: 'done', report: { triggers: [] } }), 'done')
  assert.equal(runState({ status: 'error', error: 'x' }), 'failed')
})

test('roteiro: uma ação por linha, sem vazias', () => {
  assert.deepEqual(scriptLines(' subo ao farol \n\n falo com Ilsa '), ['subo ao farol', 'falo com Ilsa'])
  assert.equal(scriptLines(Array(30).fill('x').join('\n')).length, 12)
})

test('relatório por gatilho e por missão', () => {
  const view = reportView({
    turns_requested: 3, turns_played: 2, ended: '',
    triggers: [
      { id: 't1', label: 'turn gte 1', fired: true, turn: 1 },
      { id: 't2', label: '', fired: false, turn: null },
      { id: 't3', label: 'flag porta', fired: false, already_fired: true },
    ],
    quests: [
      { id: 'sino', title: 'O sino', from: 'available', to: 'accepted', advanced: true, turn: 1, progress: { value: 0, target: 1 } },
      { id: 'mapa', title: 'O mapa', from: 'accepted', to: 'accepted', advanced: true, turn: 2, progress: { value: 1, target: 3 } },
      { id: 'divida', title: 'A dívida', from: 'hidden', to: 'hidden', advanced: false, progress: { value: 0, target: 1 } },
    ],
    errors: [{ turn: 2, message: 'LLM fora do ar' }],
  })
  assert.equal(view.headline, '2 de 3 turnos · 1 de 3 gatilhos · 2 de 3 missões · 1 erro')
  assert.equal(view.tone, 'danger')
  assert.deepEqual(view.triggers.map((row) => row.text), [
    'turn gte 1 — disparou no turno 1',
    't2 — não disparou',
    'flag porta — já tinha disparado antes do teste',
  ])
  assert.deepEqual(view.quests.map((row) => row.text), [
    'O sino — disponível → aceita, turno 1',
    'O mapa — avançou no turno 2 (1/3)',
    'A dívida — parada em "oculta"',
  ])
  assert.deepEqual(view.errors, ['Turno 2: LLM fora do ar'])
  assert.equal(reportView(null), null)
})
