import test from 'node:test'
import assert from 'node:assert/strict'
import {
  SEAT_OPTIONS, TIMER_OPTIONS, TIMER_RESOLVE_STEP_MS, canUndoAtTable, chatAuthor, clockText,
  loadSeen, mentionsMe, myNames, replySnippet, saveSeen, seatsText, secondsLeft,
  shouldSendTyping, splitMentions, tableNames, timerLabel, timerResolveDelay, typingNow,
  typingText, unreadCount, TYPING_SEND_MS, TYPING_TTL_MS,
  GM_TIMEOUT_OPTIONS, gmTimeoutLabel, showsGmTimeout, timerChipText, timerChipTitle,
} from '../src/components/coopTable.js'
import {
  loadNotifyPref, notifyPermission, saveNotifyPref, snapshotKey, stripCount, tableEvents,
  tableSnapshot, titleWithCount,
} from '../src/hooks/tableNotify.js'
import { presentTurn } from '../src/components/turnResultView.js'

const seat = (username) => ({ username, character: username })
const table = (round = {}, extra = {}) => ({
  enabled: true, dm_mode: false, shared: true, me: { username: 'ana' },
  participants: ['ana', 'bia', 'caio'], characters: { ana: 'Kael', bia: 'Lira' },
  round: { id: 'r1', status: 'open', ready: [], waiting: [], absent: [], ...round },
  ...extra,
})

function memoryStore() {
  const data = new Map()
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key),
  }
}

// ---------------------------------------------------------- cronômetros
test('timer options are off, one, two and five minutes', () => {
  assert.deepEqual(TIMER_OPTIONS, [0, 60, 120, 300])
  assert.deepEqual(TIMER_OPTIONS.map(timerLabel), ['sem tempo', '1 min', '2 min', '5 min'])
  assert.equal(timerLabel(45), '45 s')
})

test('countdown is anchored on when the server answer arrived', () => {
  assert.equal(secondsLeft(60, 1000, 1000), 60)
  assert.equal(secondsLeft(60, 1000, 31000), 30)
  assert.equal(secondsLeft(60, 1000, 999000), 0)
  assert.equal(secondsLeft(null, 1000, 2000), null)
  assert.equal(clockText(65), '1:05')
  assert.equal(clockText(59.2), '1:00')
  assert.equal(clockText(-3), '0:00')
})

test('when the round timer ends each seat waits its place in line to resolve', () => {
  const round = { ready: [seat('bia'), seat('ana')], waiting: [seat('caio')] }
  assert.equal(timerResolveDelay(table(round, { me: { username: 'bia' } })), 400)
  assert.equal(timerResolveDelay(table(round)), 400 + TIMER_RESOLVE_STEP_MS)
  assert.equal(timerResolveDelay(table(round, { me: { username: 'caio' } })), 400 + 2 * TIMER_RESOLVE_STEP_MS)
})

test('timer never resolves for a spectator, a table with a game master or a closed round', () => {
  const round = { ready: [seat('ana')] }
  assert.equal(timerResolveDelay(table(round, { me: { username: 'zeca' } })), null)
  assert.equal(timerResolveDelay(table(round, { dm_mode: true })), null)
  assert.equal(timerResolveDelay(table({ ...round, status: 'resolving' })), null)
  assert.equal(timerResolveDelay(table(round, { enabled: false })), null)
  assert.equal(timerResolveDelay(null), null)
})

test('with a game master the timer resolves only when the table chose to resolve on its own', () => {
  const round = { ready: [seat('bia')], waiting: [seat('ana')], absent: [seat('caio')] }
  const gm = { dm_mode: true, gm_timeout: 'resolve' }
  // O mestre vai na frente; os lugares esperam a vez deles depois dele.
  assert.equal(timerResolveDelay(table(round, { ...gm, me: { username: 'dono', is_gm: true } })), 400)
  assert.equal(timerResolveDelay(table(round, { ...gm, me: { username: 'bia' } })), 400 + TIMER_RESOLVE_STEP_MS)
  assert.equal(timerResolveDelay(table(round, gm)), 400 + 2 * TIMER_RESOLVE_STEP_MS)
  assert.equal(timerResolveDelay(table(round, { ...gm, me: { username: 'zeca' } })), null)
  // "Esperar o mestre": ninguém dispara, nem a aba dele.
  const wait = { dm_mode: true, gm_timeout: 'wait' }
  assert.equal(timerResolveDelay(table(round, { ...wait, me: { username: 'dono', is_gm: true } })), null)
  assert.equal(timerResolveDelay(table(round, { ...wait, me: { username: 'bia' } })), null)
})

test('the game master timeout rule has two options and shows only with a master and a timer', () => {
  assert.deepEqual(GM_TIMEOUT_OPTIONS.map(gmTimeoutLabel), ['Resolver sozinho', 'Esperar o mestre'])
  assert.equal(gmTimeoutLabel(undefined), 'Resolver sozinho')
  assert.equal(showsGmTimeout({ dm_mode: true, round_timer_s: 60 }), true)
  assert.equal(showsGmTimeout({ dm_mode: true, round_timer_s: 0 }), false)
  assert.equal(showsGmTimeout({ dm_mode: false, round_timer_s: 60 }), false)
  assert.equal(showsGmTimeout(null), false)
})

test('timer chip says when it is waiting, counting or paused', () => {
  assert.equal(timerChipText(null), '')
  assert.equal(timerChipText({ seconds: 120, running: false, remaining_s: 120 }), '⏱ 2 min · começa na 1ª ação')
  assert.equal(timerChipText({ seconds: 60, running: true, remaining_s: 42 }), '⏱ 0:42')
  assert.equal(timerChipText({ seconds: 60, running: true, remaining_s: 42 }, 7.2), '⏱ 0:08')
  assert.equal(timerChipText({ seconds: 60, running: false, paused: true, remaining_s: 40 }, null), '⏸ 0:40 · pausado')
  assert.match(timerChipTitle(table({ timer: { paused: true } })), /pausou o cronômetro/)
  assert.match(timerChipTitle(table({}, { dm_mode: true, gm_timeout: 'wait' })), /espera o mestre/)
  assert.match(timerChipTitle(table({}, { dm_mode: true, gm_timeout: 'resolve' })), /fica de fora/)
  assert.match(timerChipTitle(table()), /fica de fora/)
})

// ------------------------------------------------------ lugares e desfazer
test('seat limit goes from two to eight and reads as taken of total', () => {
  assert.deepEqual(SEAT_OPTIONS, [2, 3, 4, 5, 6, 7, 8])
  assert.equal(seatsText({ seats_taken: 3, max_seats: 5 }), '3 de 5 lugares')
  assert.equal(seatsText({ participants: ['a', 'b'] }), '2 de 5 lugares')
})

test('only the owner sees undo at a shared table; solo play keeps it', () => {
  assert.equal(canUndoAtTable({ participants: 1, isOwner: false }), true)
  assert.equal(canUndoAtTable({ participants: 3, isOwner: true }), true)
  assert.equal(canUndoAtTable({ participants: 3, isOwner: false }), false)
  // Mesa ainda não carregada: o botão não some à toa.
  assert.equal(canUndoAtTable({ participants: undefined, isOwner: undefined }), true)
  assert.equal(canUndoAtTable(), true)
})

// -------------------------------------------------------------------- chat
test('unread badge counts other people\'s messages after the last one seen', () => {
  const chat = [
    { id: 1, username: 'bia', text: 'oi' },
    { id: 2, username: 'ana', text: 'olá' },
    { id: 3, username: 'bia', text: 'vamos?' },
    { id: 4, username: 'caio', text: 'x', deleted: true },
    { id: 5, username: 'caio', text: 'bora' },
  ]
  assert.equal(unreadCount(chat, 0, 'ana'), 3)
  assert.equal(unreadCount(chat, 3, 'ana'), 1)
  assert.equal(unreadCount(chat, 5, 'ana'), 0)
  assert.equal(unreadCount(null, 0, 'ana'), 0)
})

test('last seen message is remembered per adventure and player', () => {
  const store = memoryStore()
  assert.equal(loadSeen('a1', 'ana', store), 0)
  saveSeen('a1', 'ana', 7, store)
  assert.equal(loadSeen('a1', 'ana', store), 7)
  assert.equal(loadSeen('a1', 'bia', store), 0)
  assert.equal(loadSeen('a2', 'ana', store), 0)
  const broken = { getItem() { throw new Error('blocked') }, setItem() { throw new Error('blocked') } }
  assert.equal(loadSeen('a1', 'ana', broken), 0)
  assert.doesNotThrow(() => saveSeen('a1', 'ana', 3, broken))
})

test('@name is highlighted only for people and characters at the table', () => {
  const view = table()
  const names = tableNames(view)
  assert.deepEqual(names, ['ana', 'bia', 'caio', 'Kael', 'Lira'])
  assert.deepEqual(myNames(view), ['ana', 'Kael'])
  const parts = splitMentions('oi @bia e @Kael, cadê o @zeca?', names, myNames(view))
  assert.deepEqual(parts, [
    { text: 'oi ' },
    { text: '@bia', mention: true, me: false },
    { text: ' e ' },
    { text: '@Kael', mention: true, me: true },
    { text: ', cadê o @zeca?' },
  ])
  assert.deepEqual(splitMentions('sem menção', names, []), [{ text: 'sem menção' }])
  assert.deepEqual(splitMentions('', names, []), [])
})

test('a mention needs the whole name and the longest name wins', () => {
  assert.deepEqual(splitMentions('@anabela chegou', ['ana'], ['ana']), [{ text: '@anabela chegou' }])
  const parts = splitMentions('@Ana Clara chegou', ['Ana', 'Ana Clara'], [])
  assert.equal(parts[0].text, '@Ana Clara')
  assert.equal(mentionsMe('ei @KAEL, sua vez', ['ana', 'Kael']), true)
  assert.equal(mentionsMe('ei @bia', ['ana', 'Kael']), false)
  assert.equal(mentionsMe('preço (@ana)', ['ana']), true)
})

test('chat shows the character with the login and a short quote of the reply', () => {
  const view = table()
  assert.equal(chatAuthor({ username: 'ana' }, view), 'Kael (ana)')
  assert.equal(chatAuthor({ username: 'caio' }, view), 'caio')
  const chat = [
    { id: 1, username: 'bia', text: `  ${'longa '.repeat(30)}` },
    { id: 2, username: 'caio', text: 'x', deleted: true },
  ]
  assert.equal(replySnippet(chat, null), null)
  const quote = replySnippet(chat, 1)
  assert.equal(quote.author, 'bia')
  assert.equal(quote.text.length, 60)
  assert.ok(quote.text.endsWith('…'))
  assert.deepEqual(replySnippet(chat, 2), { author: 'caio', text: 'mensagem apagada' })
  assert.deepEqual(replySnippet(chat, 99), { author: '', text: 'mensagem anterior' })
})

test('typing notice expires, skips me and is sent at most every few seconds', () => {
  const now = 100000
  const seen = { bia: now - 1000, caio: now - TYPING_TTL_MS - 1, ana: now }
  assert.deepEqual(typingNow(seen, 'ana', now), ['bia'])
  assert.equal(typingText([]), '')
  assert.equal(typingText(['bia']), 'bia está escrevendo…')
  assert.equal(typingText(['bia', 'caio']), 'bia e caio estão escrevendo…')
  assert.equal(typingText(['a', 'b', 'c']), '3 pessoas estão escrevendo…')
  assert.equal(shouldSendTyping(0, now), true)
  assert.equal(shouldSendTyping(now - 500, now), false)
  assert.equal(shouldSendTyping(now - TYPING_SEND_MS, now), true)
})

// ------------------------------------------------------------------ avisos
test('browser notices are an opt-in kept per player', () => {
  const store = memoryStore()
  assert.equal(loadNotifyPref('ana', store), false)
  saveNotifyPref('ana', true, store)
  assert.equal(loadNotifyPref('ana', store), true)
  assert.equal(loadNotifyPref('bia', store), false)
  saveNotifyPref('ana', false, store)
  assert.equal(loadNotifyPref('ana', store), false)
  assert.equal(notifyPermission(undefined), 'unsupported')
  assert.equal(notifyPermission({ permission: 'granted' }), 'granted')
  assert.equal(notifyPermission({}), 'default')
})

test('hidden tab is told about my turn, the narrated round and new chat', () => {
  const chat = [
    { id: 1, username: 'bia', text: 'antes' },
    { id: 2, username: 'ana', text: 'minha' },
    { id: 3, username: 'bia', text: 'vamos pela ponte' },
    { id: 4, username: 'caio', text: 'só pra você', to_user: 'ana' },
    { id: 5, username: 'bia', text: 'ei @Kael' },
    { id: 6, username: '', kind: 'system', text: 'A vez de Lira foi pulada.' },
    { id: 7, username: 'caio', text: 'apagada', deleted: true },
  ]
  const prev = tableSnapshot({ view: { last_round: { number: 2 } }, chat: chat.slice(0, 1), turnUser: 'bia' })
  const next = tableSnapshot({ view: { last_round: { number: 3 } }, chat, turnUser: 'ana' })
  assert.notEqual(snapshotKey(prev), snapshotKey(next))
  const events = tableEvents(prev, next, {
    me: 'ana', chat, mentioned: (text) => mentionsMe(text, ['ana', 'Kael']),
  })
  assert.deepEqual(events.map((e) => [e.kind, e.title]), [
    ['turn', 'É a sua vez'],
    ['round', 'Rodada 3 narrada'],
    ['chat', 'bia no chat da mesa'],
    ['chat', 'caio sussurrou para você'],
    ['chat', 'bia chamou você'],
    ['chat', 'Mesa'],
  ])
  assert.equal(events[2].body, 'vamos pela ponte')
})

test('nothing is announced without a change, a previous reading or a player', () => {
  const snap = tableSnapshot({ view: {}, chat: [{ id: 1, username: 'bia', text: 'oi' }], turnUser: 'ana' })
  assert.deepEqual(tableEvents(snap, snap, { me: 'ana', chat: [{ id: 1, username: 'bia', text: 'oi' }] }), [])
  assert.deepEqual(tableEvents(null, snap, { me: 'ana' }), [])
  assert.deepEqual(tableEvents(snap, snap, { me: '' }), [])
  // A vez continuar comigo não é novidade.
  const later = { ...snap, lastChat: 1 }
  assert.deepEqual(tableEvents(snap, later, { me: 'ana', chat: [] }), [])
})

test('tab title carries the count and goes back to the plain title', () => {
  assert.equal(titleWithCount('Mesa do Dragão', 3), '(3) Mesa do Dragão')
  assert.equal(titleWithCount('(3) Mesa do Dragão', 4), '(4) Mesa do Dragão')
  assert.equal(titleWithCount('Mesa', 120), '(99+) Mesa')
  assert.equal(titleWithCount('(99+) Mesa', 0), 'Mesa')
  assert.equal(stripCount('(2) (teste) Mesa'), '(teste) Mesa')
})

// -------------------------------------------------- cartão da rodada
test('round card shows one block per player with their own roll and effects', () => {
  const view = presentTurn({
    coop: true, turn: 9, outcome: null, effects: [],
    actors: [
      {
        username: 'ana', character: 'Kael', type: 'do',
        outcome: { tier: 'success', name: 'Sucesso', success: true, rank: 6, ladder: 8 },
        effects: [{ kind: 'hp', tone: 'bad', label: '-3 PV', detail: '7/10' }, { kind: 'segredo', label: 'x' }],
        refused: '',
      },
      { username: 'bia', character: 'Lira', type: 'do', outcome: null, effects: [], refused: 'A mesa não permite atacar outro jogador.' },
      { username: 'caio', character: '', outcome: null, effects: [] },
      { outcome: null },
    ],
  })
  assert.equal(view.turn, 9)
  assert.equal(view.outcome, null)
  assert.deepEqual(view.actors.map((a) => a.name), ['Kael', 'Lira', 'caio'])
  assert.equal(view.actors[0].outcome.name, 'Sucesso')
  assert.deepEqual(view.actors[0].effects.map((e) => e.label), ['-3 PV'])
  assert.equal(view.actors[1].refused, 'A mesa não permite atacar outro jogador.')
  assert.equal(view.actors[1].outcome, null)
})

test('a solo turn card has no per-player blocks', () => {
  const view = presentTurn({ turn: 2, outcome: { name: 'Falha', tier: 'failure' }, effects: [] })
  assert.equal('actors' in view, false)
  assert.equal(presentTurn({ actors: [] }), null)
})
