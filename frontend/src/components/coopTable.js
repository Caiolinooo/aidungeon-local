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
