import test from 'node:test'
import assert from 'node:assert/strict'
import {
  clientIdFor, lastChatId, mergeChat, newClientId, policyLabel, roundSummary,
  seatLabel, seatRows, shouldAutoResolve,
} from '../src/components/coopTable.js'

const view = (round = {}, extra = {}) => ({
  enabled: true, dm_mode: false, me: { username: 'ana' },
  round: { id: 'r1', status: 'open', can_resolve: true, ready: [], waiting: [], absent: [], ...round },
  ...extra,
})

test('client ids are unique strings', () => {
  const a = newClientId()
  const b = newClientId()
  assert.equal(typeof a, 'string')
  assert.ok(a.length >= 8)
  assert.notEqual(a, b)
})

test('same text after a failure reuses the client id; new text gets a new one', () => {
  let n = 0
  const make = () => `id${++n}`
  const first = clientIdFor(null, 'do', 'abro a porta', make)
  assert.equal(first.clientId, 'id1')
  const retry = clientIdFor(first.pending, 'do', '  abro a porta ', make)
  assert.equal(retry.clientId, 'id1')
  const other = clientIdFor(retry.pending, 'say', 'abro a porta', make)
  assert.equal(other.clientId, 'id2')
  const changed = clientIdFor(other.pending, 'say', 'fecho a porta', make)
  assert.equal(changed.clientId, 'id3')
})

test('round summary counts ready of total and absent', () => {
  const seat = (u) => ({ username: u, character: u })
  assert.equal(roundSummary({ status: 'open', ready: [seat('a'), seat('b')], waiting: [seat('c')] }), '2 de 3 prontos')
  assert.equal(roundSummary({ status: 'open', ready: [seat('a')], waiting: [], absent: [seat('b')] }), '1 de 1 pronto · 1 ausente')
  assert.equal(roundSummary({ status: 'resolving', ready: [seat('a')] }), 'Narrando a rodada…')
  assert.equal(roundSummary({ status: 'open' }), 'ninguém na mesa ainda')
  assert.equal(roundSummary(null), '')
})

test('policy labels fall back to wait', () => {
  assert.equal(policyLabel('wait'), 'Esperar todos')
  assert.equal(policyLabel('present'), 'Seguir com os presentes')
  assert.equal(policyLabel('???'), 'Esperar todos')
})

test('chat merge dedupes by id and sorts by id', () => {
  const prev = [{ id: 3, text: 'c' }, { id: 1, text: 'a' }]
  const out = mergeChat(prev, [{ id: 2, text: 'b' }, { id: 3, text: 'c2' }, null, { text: 'sem id' }])
  assert.deepEqual(out.map((m) => m.id), [1, 2, 3])
  assert.equal(out[2].text, 'c2')
  assert.deepEqual(mergeChat(undefined, undefined), [])
  assert.equal(lastChatId(out), 3)
  assert.equal(lastChatId([]), 0)
})

test('auto resolve only for the submitter of a ready round without a GM', () => {
  assert.equal(shouldAutoResolve(view(), { iJustSubmitted: true }), true)
  assert.equal(shouldAutoResolve(view(), { iJustSubmitted: false }), false)
  assert.equal(shouldAutoResolve(view(), {}), false)
  assert.equal(shouldAutoResolve(view({ can_resolve: false }), { iJustSubmitted: true }), false)
  assert.equal(shouldAutoResolve(view({ status: 'resolving' }), { iJustSubmitted: true }), false)
  assert.equal(shouldAutoResolve(view({}, { dm_mode: true }), { iJustSubmitted: true }), false)
  assert.equal(shouldAutoResolve(view({}, { enabled: false }), { iJustSubmitted: true }), false)
  assert.equal(shouldAutoResolve({ enabled: true }, { iJustSubmitted: true }), false)
  assert.equal(shouldAutoResolve(null, { iJustSubmitted: true }), false)
})

test('seat rows keep ready, waiting, absent order with labels', () => {
  const rows = seatRows({
    ready: [{ username: 'a', character: 'A' }],
    waiting: [{ username: 'b', character: 'B', returned: true }, { username: 'c', character: 'C' }],
    absent: [{ username: 'd', character: 'D' }],
  })
  assert.deepEqual(rows.map((r) => r.state), ['ready', 'waiting', 'waiting', 'absent'])
  assert.deepEqual(rows.map(seatLabel), ['✓ pronto', '↩ devolvida', '… aguardando', 'ausente'])
  assert.deepEqual(seatRows(null), [])
})
