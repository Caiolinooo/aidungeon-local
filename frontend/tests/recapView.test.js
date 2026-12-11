import test from 'node:test'
import assert from 'node:assert/strict'
import {
  RECAP_GAP_MS, awayText, lastActivityMs, loadSeenTurns, recapFor, recapNote, recapReason,
  recapText, saveSeenTurns, turnCount,
} from '../src/components/recapView.js'

const NOW = Date.parse('2026-12-11T12:00:00.000Z')
const at = (hoursAgo) => new Date(NOW - hoursAgo * 3600000).toISOString()

function story(turns, hoursAgo) {
  const actions = [{ id: 1, seq: 1, type: 'start', text: 'A ilha surge na névoa.', created_at: at(hoursAgo + 1) }]
  for (let i = 0; i < turns; i += 1) {
    actions.push({ id: 10 + i * 2, seq: 2 + i * 2, type: 'do', text: '> You andam', created_at: at(hoursAgo) })
    actions.push({ id: 11 + i * 2, seq: 3 + i * 2, type: 'continue', text: `Cena ${i + 1}. O vento muda.`, created_at: at(hoursAgo) })
  }
  return actions
}

function memoryStore() {
  const data = new Map()
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
  }
}

test('turnos são as respostas do narrador; a última ação data a história', () => {
  const actions = story(3, 8)
  assert.equal(turnCount(actions), 3)
  assert.equal(lastActivityMs({ updated_at: at(1) }, actions), NOW - 8 * 3600000)
  assert.equal(lastActivityMs({ updated_at: at(2) }, []), NOW - 2 * 3600000)
  assert.equal(lastActivityMs({}, []), null)
})

test('mais de 6 horas parado pede o resumo; menos, não', () => {
  assert.equal(recapReason({ lastMs: NOW - RECAP_GAP_MS - 1, nowMs: NOW, seenTurns: 3, turns: 3 }), 'gap')
  assert.equal(recapReason({ lastMs: NOW - RECAP_GAP_MS + 60000, nowMs: NOW, seenTurns: 3, turns: 3 }), '')
  assert.equal(recapReason({ lastMs: NOW - RECAP_GAP_MS - 1, nowMs: NOW, seenTurns: NaN, turns: 0 }), '')
})

test('5 ou mais turnos que você não viu pedem o resumo mesmo com a mesa ativa', () => {
  assert.equal(recapReason({ lastMs: NOW - 60000, nowMs: NOW, seenTurns: 2, turns: 7 }), 'behind')
  assert.equal(recapReason({ lastMs: NOW - 60000, nowMs: NOW, seenTurns: 3, turns: 7 }), '')
  // Nunca abriu neste navegador: não há "atraso" para medir.
  assert.equal(recapReason({ lastMs: NOW - 60000, nowMs: NOW, seenTurns: NaN, turns: 9 }), '')
})

test('o cartão usa o resumo guardado; sem resumo, o começo da última narração', () => {
  const actions = story(2, 7)
  assert.deepEqual(recapText({ story_summary: '  Vocês cruzaram o estreito.  ' }, actions),
    { text: 'Vocês cruzaram o estreito.', source: 'summary' })
  assert.deepEqual(recapText({ story_summary: '' }, actions), { text: 'Cena 2. O vento muda.', source: 'last' })
  assert.deepEqual(recapText({}, []), { text: '', source: '' })
  const long = recapText({}, [{ type: 'continue', text: `${'Frase curta. '.repeat(60)}` }])
  assert.ok(long.text.length <= 421)
  assert.ok(long.text.endsWith('.'))
})

test('recapFor junta motivo, texto e a linha de contexto', () => {
  const adventure = { story_summary: 'Vocês cruzaram o estreito e perderam o barco.' }
  const view = recapFor({ adventure, actions: story(3, 30), nowMs: NOW, seenTurns: 3 })
  assert.equal(view.reason, 'gap')
  assert.equal(view.text, adventure.story_summary)
  assert.equal(view.away, 'há 1 dia')
  assert.equal(recapNote(view), 'Última cena há 1 dia.')
  const behind = recapFor({ adventure, actions: story(8, 0.1), nowMs: NOW, seenTurns: 2 })
  assert.equal(behind.reason, 'behind')
  assert.equal(behind.missed, 6)
  assert.equal(recapNote(behind), 'A história andou 6 turnos desde a sua última visita.')
  assert.equal(recapFor({ adventure, actions: story(3, 1), nowMs: NOW, seenTurns: 3 }), null)
  // Aventura recém-criada (sem turno narrado) nunca mostra o cartão.
  assert.equal(recapFor({ adventure, actions: story(0, 48), nowMs: NOW, seenTurns: NaN }), null)
})

test('tempo fora em palavras', () => {
  assert.equal(awayText(NOW - 7 * 3600000, NOW), 'há 7 horas')
  assert.equal(awayText(NOW - 3600000, NOW), 'há 1 hora')
  assert.equal(awayText(NOW - 72 * 3600000, NOW), 'há 3 dias')
  assert.equal(awayText(NOW - 65 * 24 * 3600000, NOW), 'há 2 meses')
  assert.equal(awayText(null, NOW), '')
})

test('"até onde vi" fica no navegador, por aventura', () => {
  const store = memoryStore()
  assert.ok(Number.isNaN(loadSeenTurns('a1', store)))
  saveSeenTurns('a1', 4, store)
  saveSeenTurns('a2', 9, store)
  assert.equal(loadSeenTurns('a1', store), 4)
  assert.equal(loadSeenTurns('a2', store), 9)
  saveSeenTurns('a1', -1, store)
  assert.equal(loadSeenTurns('a1', store), 4)
  assert.ok(Number.isNaN(loadSeenTurns('', store)))
  assert.ok(Number.isNaN(loadSeenTurns('a1', null)))
})
