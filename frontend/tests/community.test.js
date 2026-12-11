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

// ------------------------------------------------- sino em todas as telas
import { createNotificationsStore, floatingBellHidden } from '../src/components/notificationsStore.js'

function fakeClock() {
  const timers = new Map()
  let next = 1
  return {
    setTimer: (fn) => { timers.set(next, fn); return next++ },
    clearTimer: (id) => timers.delete(id),
    tick: () => { for (const fn of [...timers.values()]) fn() },
    count: () => timers.size,
  }
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0))

test('many bells share one poll per tab and stop when the last one leaves', async () => {
  const clock = fakeClock()
  let calls = 0
  let hidden = false
  let visible = null
  const store = createNotificationsStore({
    fetchList: async () => { calls += 1; return { unread: 2, items: [{ id: 1 }, { id: 2 }] } },
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
    isHidden: () => hidden,
    onVisible: (fn) => { visible = fn; return () => { visible = null } },
  })
  assert.equal(store.polling(), false)
  let seen = 0
  const offA = store.subscribe(() => { seen += 1 })
  const offB = store.subscribe(() => {})
  const offC = store.subscribe(() => {})
  await settle()
  assert.equal(calls, 1)             // três sinos, uma leitura
  assert.equal(clock.count(), 1)     // e um relógio só
  assert.equal(store.getSnapshot().unread, 2)
  assert.ok(seen >= 1)

  clock.tick(); await settle()
  assert.equal(calls, 2)
  hidden = true                      // aba escondida não lê
  clock.tick(); await settle()
  assert.equal(calls, 2)
  hidden = false
  visible(); await settle()          // voltou para a aba: lê na hora
  assert.equal(calls, 3)

  offA(); offB()
  assert.equal(store.polling(), true)
  offC()
  assert.equal(store.polling(), false)
  assert.equal(clock.count(), 0)
  assert.equal(visible, null)
  assert.deepEqual(store.getSnapshot(), { unread: 0, items: [], loaded: false }) // outra conta não herda
})

test('overlapping refreshes collapse and a network failure keeps the last list', async () => {
  const clock = fakeClock()
  let calls = 0
  let fail = false
  const store = createNotificationsStore({
    fetchList: async () => { calls += 1; if (fail) throw new Error('offline'); return { unread: 1, items: [{ id: 7 }] } },
    setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  const off = store.subscribe(() => {})
  store.refresh(); store.refresh()
  await settle()
  assert.equal(calls, 1)
  fail = true
  await store.refresh()
  assert.equal(store.getSnapshot().unread, 1)
  off()
})

test('marking read updates every bell at once', async () => {
  const clock = fakeClock()
  const store = createNotificationsStore({
    fetchList: async () => ({ unread: 3, items: [{ id: 1 }, { id: 2 }, { id: 3, read_at: 'x' }, { id: 4 }] }),
    setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  const off = store.subscribe(() => {})
  await settle()
  store.markReadLocal([2, 3])
  assert.equal(store.getSnapshot().unread, 2)
  assert.ok(store.getSnapshot().items[1].read_at)
  assert.equal(store.getSnapshot().items[0].read_at, undefined)
  store.markReadLocal()
  assert.equal(store.getSnapshot().unread, 0)
  assert.ok(store.getSnapshot().items.every((item) => item.read_at))
  off()
})

test('floating bell hides when the page scrolls, not when a small box does', () => {
  const page = { clientHeight: 800, viewportHeight: 844 }
  assert.equal(floatingBellHidden({ ...page, scrollTop: 0 }), false)
  assert.equal(floatingBellHidden({ ...page, scrollTop: 300 }), true)
  assert.equal(floatingBellHidden({ ...page, scrollTop: 10 }, true), false)
  // Lista pequena rolando dentro da página: fica como estava.
  assert.equal(floatingBellHidden({ scrollTop: 300, clientHeight: 200, viewportHeight: 844 }, false), false)
  assert.equal(floatingBellHidden({ scrollTop: 0, clientHeight: 200, viewportHeight: 844 }, true), true)
})

test('the owner is told when a player shares a scene of the table', () => {
  assert.deepEqual(
    notificationView({ kind: 'scene_share', payload: { adventure_id: 'a1', title: 'Farol', by: 'Mira' } }),
    { text: 'Mira compartilhou uma cena de «Farol».', to: '/play/a1' })
})

// ------------------------------------- preferências por evento, não por relógio
import {
  PREFS_KEY, THEME_KEY, VOICE_KEY, applyRemote, shouldPull, storageChange,
} from '../src/prefsSync.js'

test('a change in another tab applies here without ping-pong', () => {
  const local = { theme: 'obsidian', reader: { fontSize: 19, fontFamily: 'serif' } }
  assert.deepEqual(storageChange({ key: THEME_KEY, newValue: 'oled' }, local), { kind: 'theme', theme: 'oled' })
  assert.equal(storageChange({ key: THEME_KEY, newValue: 'obsidian' }, local), null)   // já está assim
  assert.equal(storageChange({ key: THEME_KEY, newValue: 'neon' }, local), null)       // tema desconhecido
  assert.equal(storageChange({ key: THEME_KEY, newValue: null }, local), null)

  assert.deepEqual(
    storageChange({ key: PREFS_KEY, newValue: '{"fontFamily":"serif","fontSize":22}' }, local),
    { kind: 'reader', reader: { fontSize: 22, fontFamily: 'serif' } })
  // Mesmo conteúdo em outra ordem de chaves: nada a fazer (é o que encerra a conversa entre abas).
  assert.equal(storageChange({ key: PREFS_KEY, newValue: '{"fontFamily":"serif","fontSize":19}' }, local), null)
  assert.equal(storageChange({ key: PREFS_KEY, newValue: 'lixo' }, local), null)
  assert.equal(storageChange({ key: PREFS_KEY, newValue: '[1]' }, local), null)

  assert.deepEqual(storageChange({ key: VOICE_KEY, newValue: '{"speed":1.5,"volume":0.8}' }, local),
    { kind: 'voice', voice: { speed: 1.5, volume: 0.8 } })
  assert.equal(storageChange({ key: 'outra-coisa', newValue: 'x' }, local), null)
})

test('login or logout in another tab is a session event', () => {
  assert.deepEqual(storageChange({ key: 'aidl_token', newValue: 'abc' }, {}), { kind: 'session' })
  assert.deepEqual(storageChange({ key: 'aidl_token', newValue: null }, {}), { kind: 'session' })
  assert.deepEqual(storageChange({ key: null }, {}), { kind: 'session' }) // localStorage.clear()
})

test('the account is re-read on return to the tab, not on a fast timer', () => {
  const base = { session: 'tok', pending: false, hidden: false, now: 100000, lastPull: 0 }
  assert.equal(shouldPull(base), true)
  assert.equal(shouldPull({ ...base, session: '' }), false)
  assert.equal(shouldPull({ ...base, pending: true }), false)   // mudança local ainda subindo
  assert.equal(shouldPull({ ...base, hidden: true }), false)
  assert.equal(shouldPull({ ...base, lastPull: 95000 }), false) // foco + visibilidade juntos
  assert.equal(shouldPull({ ...base, lastPull: 80000 }), true)
})

test('a change made on another device wins; an unchanged stamp does nothing', () => {
  const local = { theme: 'obsidian', reader: { fontSize: 19 } }
  const same = applyRemote(local, { prefs: { theme: 'oled' }, updated_at: 't1' }, 't1')
  assert.deepEqual(same, { changed: false, stamp: 't1' })

  const moved = applyRemote(local, { prefs: { theme: 'oled', reader: { fontSize: 22 } }, updated_at: 't2' }, 't1')
  assert.equal(moved.changed, true)
  assert.equal(moved.stamp, 't2')
  assert.equal(moved.theme, 'oled')
  assert.deepEqual(moved.reader, { fontSize: 22 })

  // Carimbo novo, mesmo conteúdo (a gravação partiu daqui): só guarda o carimbo.
  const echo = applyRemote(local, { prefs: { theme: 'obsidian', reader: { fontSize: 19 } }, updated_at: 't3' }, 't2')
  assert.deepEqual([echo.changed, echo.stamp], [false, 't3'])
  // Conta sem preferências gravadas.
  assert.deepEqual(applyRemote(local, { prefs: {}, updated_at: null }, null), { changed: false, stamp: null })
})
