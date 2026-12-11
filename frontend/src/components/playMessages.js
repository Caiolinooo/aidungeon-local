// Falhas comuns do turno. O código do erro decide; o texto do servidor só
// conta quando o erro chega sem código (aceita o texto atual e o antigo, em
// inglês). A tela mostra o que o jogador precisa saber e o que acontece com o
// texto dele.
// Sem React, para os testes do node --test.

export const BUSY_TEXT = 'Aguarde, o narrador ainda está escrevendo.'
export const DOWN_TEXT = 'O narrador está indisponível agora.'
export const KEPT_TEXT = 'Seu texto continua no campo.'
// O servidor guarda a ação do jogador mesmo quando a narração falha: ela já
// está no feed, e reenviar o texto criaria uma ação repetida.
export const RECORDED_TEXT = 'Sua ação ficou registrada: toque em Continuar quando ele voltar.'
export const FAILED_TEXT = 'A geração falhou'

const BUSY_CODES = new Set(['generation_in_progress'])
const DOWN_CODES = new Set(['unreachable', 'llm_unreachable'])
const BUSY_RE = /já há uma geração em andamento|generation is already running/i
const DOWN_RE = /IA fora do ar|a IA está indisponível|llm unreachable|llm service unavailable/i

function messageOf(error) {
  if (typeof error === 'string') return error
  return typeof error?.message === 'string' ? error.message : ''
}

// 'busy' (já há uma narração em curso), 'down' (narrador fora do ar) ou ''.
export function turnErrorKind(error, meta) {
  const code = String(meta?.code || error?.code || '')
  const message = messageOf(error)
  if (BUSY_CODES.has(code) || BUSY_RE.test(message)) return 'busy'
  if (DOWN_CODES.has(code) || DOWN_RE.test(message)) return 'down'
  return ''
}

// Texto do aviso e se o que o jogador escreveu deve ficar no campo.
// `hasText`: o pedido levava texto do jogador (ação), não um Continuar.
// `recorded`: a ação do jogador entrou no feed apesar da falha (o texto sai do
// campo; falta só a narração).
export function friendlyTurnError(error, meta, { hasText = false, recorded = false } = {}) {
  const kind = turnErrorKind(error, meta)
  const keepText = hasText && !recorded
  if (kind === 'busy') return { kind, text: BUSY_TEXT, keepText }
  if (kind === 'down') {
    const tail = recorded ? RECORDED_TEXT : (hasText ? KEPT_TEXT : '')
    return { kind, text: tail ? `${DOWN_TEXT} ${tail}` : DOWN_TEXT, keepText }
  }
  const base = messageOf(error) || FAILED_TEXT
  if (!recorded) return { kind: '', text: base, keepText: false }
  return { kind: '', text: `${/[.!?…]$/.test(base) ? base : `${base}.`} ${RECORDED_TEXT}`, keepText: false }
}

// Para onde ir depois de "Duplicar campanha": a cópia aberta no jogo.
export function copyPlayPath(copy) {
  const id = typeof copy?.id === 'string' ? copy.id.trim() : ''
  return id ? `/play/${encodeURIComponent(id)}` : ''
}
