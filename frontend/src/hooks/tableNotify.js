/** Avisos da mesa compartilhada com a aba oculta: o que mudou entre duas
 * leituras e como isso vira aviso do navegador e contagem no título. Lógica
 * pura; quem toca em `Notification` e `document` é o useTableNotifications. */

const prefKey = (user) => `aidl:table-notify:${user || ''}`

/** Avisos do navegador são escolha de cada jogador, neste aparelho. */
export function loadNotifyPref(user, store = globalThis.localStorage) {
  try {
    return store?.getItem(prefKey(user)) === '1'
  } catch {
    return false
  }
}

export function saveNotifyPref(user, on, store = globalThis.localStorage) {
  try {
    if (on) store?.setItem(prefKey(user), '1')
    else store?.removeItem(prefKey(user))
  } catch { /* armazenamento bloqueado: a escolha vale só até recarregar */ }
}

/** Retrato do que interessa avisar: de quem é a vez, a última rodada narrada e
 * a última mensagem do chat. */
export function tableSnapshot({ view, chat, turnUser } = {}) {
  const messages = chat || []
  return {
    turnUser: turnUser || '',
    round: Number(view?.last_round?.number) || 0,
    lastChat: messages.length ? Number(messages[messages.length - 1].id) || 0 : 0,
  }
}

export const snapshotKey = (snap) => `${snap.turnUser}|${snap.round}|${snap.lastChat}`

const short = (text, limit = 90) => {
  const clean = String(text || '').replace(/\s+/g, ' ').trim()
  return clean.length > limit ? `${clean.slice(0, limit - 1)}…` : clean
}

/** Eventos entre dois retratos, na ordem em que valem ser avisados:
 * [{ kind: 'turn' | 'round' | 'chat', title, body }]. `mentioned(text)` diz se a
 * mensagem me chama por `@nome`. */
export function tableEvents(prev, next, { me = '', chat = [], mentioned = () => false } = {}) {
  if (!prev || !next || !me) return []
  const out = []
  if (next.turnUser === me && prev.turnUser !== me) {
    out.push({ kind: 'turn', title: 'É a sua vez', body: 'A mesa está esperando a sua ação.' })
  }
  if (next.round > prev.round) {
    out.push({ kind: 'round', title: `Rodada ${next.round} narrada`, body: 'A história andou. Veja o que aconteceu.' })
  }
  for (const m of chat || []) {
    if (Number(m?.id) <= prev.lastChat || m.username === me || m.deleted) continue
    if (m.kind === 'system') {
      out.push({ kind: 'chat', title: 'Mesa', body: short(m.text) })
    } else if (m.to_user) {
      out.push({ kind: 'chat', title: `${m.username} sussurrou para você`, body: short(m.text) })
    } else if (mentioned(m.text)) {
      out.push({ kind: 'chat', title: `${m.username} chamou você`, body: short(m.text) })
    } else {
      out.push({ kind: 'chat', title: `${m.username} no chat da mesa`, body: short(m.text) })
    }
  }
  return out
}

const COUNT_RE = /^\(\d+\+?\)\s+/

export const stripCount = (title) => String(title || '').replace(COUNT_RE, '')

/** "(3) Título": quantos avisos chegaram enquanto a aba estava oculta. */
export function titleWithCount(title, count) {
  const base = stripCount(title)
  const n = Math.max(0, Math.floor(Number(count) || 0))
  if (!n) return base
  return `(${n > 99 ? '99+' : n}) ${base}`
}

/** 'granted' | 'default' | 'denied' | 'unsupported'. */
export function notifyPermission(api = globalThis.Notification) {
  if (typeof api === 'undefined' || api === null) return 'unsupported'
  return api.permission || 'default'
}
