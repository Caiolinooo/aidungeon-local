// Regras puras da mesa cooperativa (sem React), testadas em tests/coop.test.js.

export function newClientId() {
  const c = globalThis.crypto
  if (c?.randomUUID) return c.randomUUID()
  return `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`
}

/** Reaproveita o client_id quando o mesmo texto é reenviado depois de uma falha,
 * para o servidor deduplicar. Devolve { pending, clientId }; `pending` é o que o
 * chamador guarda até o envio dar certo (aí zera, porque o servidor procura o
 * client_id em todas as rodadas). */
export function clientIdFor(pending, type, text, make = newClientId) {
  const key = `${type}\u0000${String(text || '').trim()}`
  if (pending?.key === key && pending.clientId) return { pending, clientId: pending.clientId }
  const next = { key, clientId: make() }
  return { pending: next, clientId: next.clientId }
}

export function roundSummary(round) {
  if (!round) return ''
  if (round.status === 'resolving') return 'Narrando a rodada…'
  const ready = round.ready?.length || 0
  const total = ready + (round.waiting?.length || 0)
  const absent = round.absent?.length || 0
  const base = total ? `${ready} de ${total} ${total === 1 ? 'pronto' : 'prontos'}` : 'ninguém na mesa ainda'
  return absent ? `${base} · ${absent} ${absent === 1 ? 'ausente' : 'ausentes'}` : base
}

export const POLICY_LABELS = { wait: 'Esperar todos', present: 'Seguir com os presentes' }

export function policyLabel(policy) {
  return POLICY_LABELS[policy] || POLICY_LABELS.wait
}

/** Une mensagens do chat sem repetir (por id) e em ordem de id. */
export function mergeChat(prev, incoming) {
  const byId = new Map()
  for (const m of [...(prev || []), ...(incoming || [])]) {
    if (m && m.id != null) byId.set(Number(m.id), m)
  }
  return [...byId.values()].sort((a, b) => Number(a.id) - Number(b.id))
}

export function lastChatId(messages) {
  return (messages || []).reduce((max, m) => Math.max(max, Number(m?.id) || 0), 0)
}

/** Só o cliente de quem acabou de mandar a última intenção dispara a narração
 * (o servidor trava a rodada com CAS, então corrida é inofensiva). Com mestre,
 * quem resolve é ele, pelo botão. */
export function shouldAutoResolve(view, { iJustSubmitted = false } = {}) {
  const round = view?.round
  return !!(view?.enabled && round && round.status === 'open' && round.can_resolve
    && !view.dm_mode && iJustSubmitted)
}

/** Linhas de prontidão: [{ username, character, state, present, returned }]. */
export function seatRows(round) {
  if (!round) return []
  const rows = []
  for (const s of round.ready || []) rows.push({ ...s, state: 'ready' })
  for (const s of round.waiting || []) rows.push({ ...s, state: 'waiting' })
  for (const s of round.absent || []) rows.push({ ...s, state: 'absent' })
  return rows
}

export const SEAT_LABELS = { ready: '✓ pronto', waiting: '… aguardando', absent: 'ausente' }

export function seatLabel(row) {
  if (row?.state === 'waiting' && row.returned) return '↩ devolvida'
  return SEAT_LABELS[row?.state] || ''
}

// ------------------------------------------------------------- cronômetros
export const TIMER_OPTIONS = [0, 60, 120, 300]

export function timerLabel(seconds) {
  const s = Number(seconds) || 0
  if (!s) return 'sem tempo'
  return s % 60 === 0 ? `${s / 60} min` : `${s} s`
}

/** "1:05" para a contagem; nunca negativo. */
export function clockText(seconds) {
  const s = Math.max(0, Math.ceil(Number(seconds) || 0))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** O servidor manda quantos segundos faltam; o cliente ancora isso no próprio
 * relógio (`receivedAt`) para contar sem depender da hora do computador. */
export function secondsLeft(remaining, receivedAt, now = Date.now()) {
  if (remaining == null) return null
  return Math.max(0, Number(remaining) - (now - receivedAt) / 1000)
}

/** A contagem da rodada zerou: em quantos ms esta aba tenta disparar a narração.
 * Cada lugar espera a sua posição na fila (prontos primeiro), para que uma aba
 * fechada não trave a mesa e duas abas não disparem juntas. `null`: não é comigo
 * (mesa com mestre, que resolve pelo botão, ou fora da rodada). */
export const TIMER_RESOLVE_STEP_MS = 1500

export function timerResolveDelay(view) {
  const round = view?.round
  if (!view?.enabled || view.dm_mode || !round || round.status !== 'open') return null
  const order = [...(round.ready || []), ...(round.waiting || []), ...(round.absent || [])]
    .map((seat) => seat.username)
  const at = order.indexOf(view.me?.username)
  return at < 0 ? null : 400 + at * TIMER_RESOLVE_STEP_MS
}

// --------------------------------------------------------------- lugares
export const SEAT_OPTIONS = [2, 3, 4, 5, 6, 7, 8]

export function seatsText(view) {
  const taken = Number(view?.seats_taken) || (view?.participants?.length ?? 0)
  const max = Number(view?.max_seats) || 5
  return `${taken} de ${max} lugares`
}

// ----------------------------------------------------------------- desfazer
/** Mesa com outros participantes: só o dono (que é o mestre, quando há) desfaz. */
export function canUndoAtTable({ participants = 1, isOwner = false } = {}) {
  return !(Number(participants) > 1) || Boolean(isOwner)
}

// --------------------------------------------------------------------- chat
/** Mensagens de outras pessoas depois da última que eu vi. */
export function unreadCount(messages, seenId, me) {
  return (messages || []).filter((m) => (
    Number(m?.id) > Number(seenId || 0) && m.username !== me && !m.deleted
  )).length
}

const seenKey = (adventureId, user) => `aidl:coop-chat-seen:${adventureId}:${user || ''}`

export function loadSeen(adventureId, user, store = globalThis.localStorage) {
  try {
    return Math.max(0, Number(store?.getItem(seenKey(adventureId, user))) || 0)
  } catch {
    return 0
  }
}

export function saveSeen(adventureId, user, id, store = globalThis.localStorage) {
  try {
    store?.setItem(seenKey(adventureId, user), String(Math.max(0, Number(id) || 0)))
  } catch { /* armazenamento cheio ou bloqueado: a contagem só não persiste */ }
}

const escapeRe = (text) => String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Parte o texto em trechos para destacar `@nome`. Só nomes da mesa viram menção;
 * `me` marca as que são comigo. Nomes mais longos casam primeiro ("@Ana Clara"). */
export function splitMentions(text, names = [], mine = []) {
  const raw = String(text ?? '')
  const known = [...new Set((names || []).map((n) => String(n || '').trim()).filter(Boolean))]
    .sort((a, b) => b.length - a.length)
  if (!known.length || !raw.includes('@')) return raw ? [{ text: raw }] : []
  const own = new Set((mine || []).map((n) => String(n || '').trim().toLowerCase()).filter(Boolean))
  const re = new RegExp(`@(${known.map(escapeRe).join('|')})(?![\\p{L}\\p{N}_])`, 'giu')
  const out = []
  let last = 0
  for (const match of raw.matchAll(re)) {
    if (match.index > last) out.push({ text: raw.slice(last, match.index) })
    out.push({ text: match[0], mention: true, me: own.has(match[1].toLowerCase()) })
    last = match.index + match[0].length
  }
  if (last < raw.length) out.push({ text: raw.slice(last) })
  return out
}

export function mentionsMe(text, mine = []) {
  return splitMentions(text, mine, mine).some((part) => part.me)
}

/** Nomes que valem em `@`: logins e personagens da mesa. */
export function tableNames(view) {
  const chars = view?.characters && typeof view.characters === 'object' ? view.characters : {}
  return [...new Set([...(view?.participants || []), ...Object.values(chars)].filter(Boolean))]
}

export function myNames(view) {
  const me = view?.me?.username || ''
  return [me, view?.characters?.[me] || ''].filter(Boolean)
}

/** Quem aparece no chat: "Kael (ana)" quando há personagem. */
export function chatAuthor(message, view) {
  const user = message?.username || ''
  const character = view?.characters?.[user] || ''
  return character && character !== user ? `${character} (${user})` : user
}

/** Trecho curto da mensagem respondida; some se ela não está na lista. */
export function replySnippet(messages, replyTo, limit = 60) {
  if (!replyTo) return null
  const found = (messages || []).find((m) => Number(m?.id) === Number(replyTo))
  if (!found) return { author: '', text: 'mensagem anterior' }
  if (found.deleted) return { author: found.username, text: 'mensagem apagada' }
  const clean = String(found.text || '').replace(/\s+/g, ' ').trim()
  return { author: found.username, text: clean.length > limit ? `${clean.slice(0, limit - 1)}…` : clean }
}

export const TYPING_TTL_MS = 4000
export const TYPING_SEND_MS = 2500

/** Quem ainda está escrevendo (aviso recente), sem contar comigo. */
export function typingNow(seen, me, now = Date.now()) {
  return Object.entries(seen || {})
    .filter(([user, at]) => user && user !== me && now - Number(at) < TYPING_TTL_MS)
    .map(([user]) => user)
    .sort()
}

export function typingText(users) {
  const list = users || []
  if (list.length === 0) return ''
  if (list.length === 1) return `${list[0]} está escrevendo…`
  if (list.length === 2) return `${list[0]} e ${list[1]} estão escrevendo…`
  return `${list.length} pessoas estão escrevendo…`
}

/** Um aviso de digitação no máximo a cada TYPING_SEND_MS. */
export function shouldSendTyping(lastSentAt, now = Date.now()) {
  return !lastSentAt || now - lastSentAt >= TYPING_SEND_MS
}
