import test from 'node:test'
import assert from 'node:assert/strict'
import {
  badgeText, maintenanceText, minutesLeft, notificationView, parseMaintenanceEvent,
} from '../src/components/notificationsView.js'
import { hydrate, samePrefs, toServerPrefs } from '../src/prefsSync.js'
import { joinLabel, tableLine } from '../src/components/openTablesView.js'

test('each notification kind has a sentence and a destination', () => {
  assert.deepEqual(
    notificationView({ kind: 'new_version', payload: { publication_id: 'p1', title: 'Porto', version: 3 } }),
    { text: '«Porto» ganhou a versão 3.', to: '/catalog?pub=p1' })
  assert.deepEqual(
    notificationView({ kind: 'feedback_reply', payload: { publication_id: 'p1', title: 'Porto', by: 'Mira' } }),
    { text: 'Mira respondeu à sua avaliação de «Porto».', to: '/catalog?pub=p1&tab=avaliacoes' })
  assert.deepEqual(
    notificationView({ kind: 'remix', payload: { publication_id: 'p1', title: 'Porto', by: 'Davi' } }),
    { text: 'Davi fez um remix de «Porto».', to: '/catalog?pub=p1' })
  assert.deepEqual(notificationView({ kind: 'follow', payload: { by: 'Mira' } }),
    { text: 'Mira começou a seguir você.', to: '/u/Mira' })
  assert.equal(notificationView({ kind: 'other' }).to, '/catalog')
})

test('unread badge caps at 9+', () => {
  assert.equal(badgeText(0), '')
  assert.equal(badgeText(3), '3')
  assert.equal(badgeText(42), '9+')
})

test('maintenance banner counts down from the notice time', () => {
  const now = Date.parse('2026-12-11T12:00:00Z')
  const state = { active: true, until: '2026-12-11T12:07:30Z', minutes: 10, message: 'Troca de modelo.' }
  assert.equal(minutesLeft(state, now), 8)
  assert.equal(maintenanceText(state, now), 'Troca de modelo. Voltamos em ~8 min.')
  assert.equal(maintenanceText({ ...state, message: '' }, now), 'Manutenção no servidor. Voltamos em ~8 min.')
  assert.equal(maintenanceText(state, Date.parse('2026-12-11T12:08:00Z')), '')
  assert.equal(maintenanceText({ active: false }, now), '')
  assert.deepEqual(parseMaintenanceEvent('{"active":true,"minutes":5}'), { active: true, minutes: 5 })
  assert.deepEqual(parseMaintenanceEvent('nope'), { active: false })
})

test('account preferences win over the device at login; empty server gets seeded', () => {
  const local = { theme: 'obsidian', reader: { fontSize: 19, fontFamily: 'serif' } }
  const fromServer = hydrate(local, { theme: 'oled', reader: { fontSize: 22 } })
  assert.equal(fromServer.theme, 'oled')
  assert.deepEqual(fromServer.reader, { fontSize: 22, fontFamily: 'serif' })
  assert.equal(fromServer.changedLocal, true)
  assert.equal(fromServer.needsPush, true) // o servidor ainda não tinha fontFamily

  const empty = hydrate(local, {})
  assert.equal(empty.theme, 'obsidian')
  assert.equal(empty.changedLocal, false)
  assert.equal(empty.needsPush, true)

  const same = hydrate(local, { theme: 'obsidian', reader: { fontFamily: 'serif', fontSize: 19 } })
  assert.equal(same.changedLocal, false)
  assert.equal(same.needsPush, false)
  assert.ok(samePrefs({ a: 1, b: { c: 2 } }, { b: { c: 2 }, a: 1 }))
  assert.deepEqual(toServerPrefs('oled', { fontSize: 20 }), { theme: 'oled', reader: { fontSize: 20 } })
})

test('open table line and join label', () => {
  assert.equal(tableLine({ owner: 'Mira', players: 1 }), 'Mesa de Mira · 1 jogador')
  assert.equal(tableLine({ owner: 'Mira', players: 3 }), 'Mesa de Mira · 3 jogadores')
  assert.equal(joinLabel({ joined: true }), 'Voltar à mesa')
  assert.equal(joinLabel({ joined: false }), 'Entrar na mesa')
  assert.equal(joinLabel({ joined: false }, true), 'Entrando…')
})
