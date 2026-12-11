// Cartão "Anteriormente…": quando a aventura é reaberta depois de um tempo
// (ou a história andou sem você), um resumo curto acima do feed. Só leitura:
// não é ação, não entra na história nem no contexto do narrador.
// Regras puras, sem React, para os testes do node --test.

export const RECAP_GAP_MS = 6 * 60 * 60 * 1000
export const RECAP_TURNS_BEHIND = 5
const SEEN_KEY = (id) => `aidl:seen-turns:${id}`
const EXCERPT_CHARS = 420

function clean(value) {
  return typeof value === 'string' ? value.replace(/\r\n/g, '\n').trim() : ''
}

// Turnos narrados até agora (respostas da IA).
export function turnCount(actions) {
  return (Array.isArray(actions) ? actions : []).filter((action) => action?.type === 'continue').length
}

function stamp(value) {
  const ms = typeof value === 'string' && value ? Date.parse(value) : NaN
  return Number.isFinite(ms) ? ms : null
}

// Último movimento da história: a ação mais recente; sem ações com data, o
// `updated_at` da aventura.
export function lastActivityMs(adventure, actions) {
  let latest = null
  for (const action of Array.isArray(actions) ? actions : []) {
    const ms = stamp(action?.created_at)
    if (ms != null && (latest == null || ms > latest)) latest = ms
  }
  return latest ?? stamp(adventure?.updated_at)
}

// 'gap' (mais de 6 h parado), 'behind' (5+ turnos que você não viu) ou ''.
export function recapReason({ lastMs, nowMs, seenTurns, turns }) {
  if (!(turns > 0)) return ''
  if (Number.isFinite(seenTurns) && seenTurns >= 0 && turns - seenTurns >= RECAP_TURNS_BEHIND) return 'behind'
  if (lastMs != null && Number.isFinite(nowMs) && nowMs - lastMs > RECAP_GAP_MS) return 'gap'
  return ''
}

// "há 7 horas", "há 3 dias". Vazio quando não dá para dizer.
export function awayText(lastMs, nowMs) {
  if (lastMs == null || !Number.isFinite(nowMs) || nowMs <= lastMs) return ''
  const hours = Math.floor((nowMs - lastMs) / 3600000)
  if (hours < 1) return ''
  if (hours < 24) return `há ${hours} ${hours === 1 ? 'hora' : 'horas'}`
  const days = Math.floor(hours / 24)
  if (days < 30) return `há ${days} ${days === 1 ? 'dia' : 'dias'}`
  const months = Math.floor(days / 30)
  return `há ${months} ${months === 1 ? 'mês' : 'meses'}`
}

// Corta em fim de frase, sem partir palavra.
function excerpt(text, limit = EXCERPT_CHARS) {
  const flat = clean(text).replace(/\s+/g, ' ')
  if (flat.length <= limit) return flat
  const cut = flat.slice(0, limit)
  const end = Math.max(cut.lastIndexOf('. '), cut.lastIndexOf('! '), cut.lastIndexOf('? '))
  if (end >= limit * 0.4) return cut.slice(0, end + 1)
  return `${cut.slice(0, cut.lastIndexOf(' ') > 0 ? cut.lastIndexOf(' ') : limit)}…`
}

// Texto do cartão: o resumo guardado da história; sem resumo ainda (aventura
// curta), o começo da última narração.
export function recapText(adventure, actions) {
  const summary = clean(adventure?.story_summary)
  if (summary) return { text: summary, source: 'summary' }
  const list = Array.isArray(actions) ? actions : []
  for (let i = list.length - 1; i >= 0; i -= 1) {
    const action = list[i]
    if (action?.type !== 'continue' && action?.type !== 'start') continue
    const text = excerpt(action.text)
    if (text) return { text, source: 'last' }
  }
  return { text: '', source: '' }
}

// Tudo junto: o cartão a mostrar ao abrir a aventura, ou null.
export function recapFor({ adventure, actions, nowMs, seenTurns }) {
  const turns = turnCount(actions)
  const lastMs = lastActivityMs(adventure, actions)
  const reason = recapReason({ lastMs, nowMs, seenTurns, turns })
  if (!reason) return null
  const { text, source } = recapText(adventure, actions)
  if (!text) return null
  const missed = Number.isFinite(seenTurns) && seenTurns >= 0 ? Math.max(0, turns - seenTurns) : 0
  return {
    reason,
    text,
    source,
    away: awayText(lastMs, nowMs),
    missed: reason === 'behind' ? missed : 0,
    turns,
  }
}

// Linha de contexto do cartão.
export function recapNote(view) {
  if (!view) return ''
  if (view.reason === 'behind' && view.missed > 0) {
    return `A história andou ${view.missed} turnos desde a sua última visita.`
  }
  return view.away ? `Última cena ${view.away}.` : ''
}

function storage() {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

// Até que turno este navegador já viu a aventura. NaN = nunca abriu aqui.
export function loadSeenTurns(adventureId, store = storage()) {
  if (!adventureId) return NaN
  try {
    const raw = store?.getItem(SEEN_KEY(adventureId))
    const value = raw == null || raw === '' ? NaN : Number(raw)
    return Number.isInteger(value) && value >= 0 ? value : NaN
  } catch {
    return NaN
  }
}

export function saveSeenTurns(adventureId, turns, store = storage()) {
  if (!adventureId || !Number.isInteger(turns) || turns < 0) return
  try {
    store?.setItem(SEEN_KEY(adventureId), String(turns))
  } catch { /* navegador sem armazenamento: só não lembra */ }
}
