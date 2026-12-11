// Lógica pura dos dois assistentes do Studio: o que edita o mundo do cenário
// (proposta em JSON Patch) e o do dono dentro da partida (cards, fichas, mundo,
// missões, facções, eventos e mapa).

const MAX_HISTORY = 8
const TONES = { add: 'add', remove: 'remove', replace: 'change' }
const MARKS = { add: '+', remove: '−', change: '~' }

function clip(value, max = 160) {
  if (value === undefined || value === null || value === '') return ''
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

/** Conversa que volta para a IA: só as últimas falas, sem as propostas. */
export function historyOf(messages) {
  return (Array.isArray(messages) ? messages : [])
    .filter((item) => item && (item.role === 'user' || item.role === 'assistant') && String(item.content || '').trim())
    .slice(-MAX_HISTORY)
    .map((item) => ({ role: item.role, content: String(item.content).trim() }))
}

/** Proposta do assistente do mundo pronta para a tela: linhas, erros e se dá para aplicar. */
export function proposalView(proposal) {
  if (!proposal) return null
  const validation = proposal.validation || {}
  const lines = (proposal.summary || []).map((row, index) => {
    const tone = TONES[row.op] || 'change'
    return {
      key: `${index}-${row.path}`, tone, mark: MARKS[tone], text: row.text || row.path,
      before: tone === 'add' ? '' : clip(row.before), after: tone === 'remove' ? '' : clip(row.after),
    }
  })
  const errors = validation.errors || []
  const patch = Array.isArray(proposal.patch) ? proposal.patch : []
  return {
    reply: proposal.reply || '',
    lines,
    errors,
    warnings: validation.warnings || [],
    canApply: patch.length > 0 && validation.ok === true,
    // Resposta sem mudança (uma pergunta respondida) não é erro para mostrar.
    empty: patch.length === 0 && lines.length === 0,
  }
}

/** Mudanças já aplicadas no mundo, a mais nova primeiro. */
export function entryRows(entries) {
  return (Array.isArray(entries) ? entries : []).map((entry) => ({
    id: entry.id,
    title: entry.request || (entry.summary || [])[0] || 'Mudança do assistente',
    lines: entry.summary || [],
    state: entry.undone_at ? 'undone' : entry.can_undo ? 'open' : 'locked',
    hint: entry.undone_at ? 'Desfeita.' : entry.can_undo ? '' : 'O mundo mudou depois dela.',
  }))
}

// Onde cada tipo de mudança do assistente da partida mexe.
const SAVE_KINDS = {
  card: 'Card', actor: 'Ficha', world: 'Mundo', quest: 'Missão', faction: 'Facção', event: 'Evento',
  arc: 'Arco', trigger: 'Gatilho', flag: 'Marca', place: 'Mapa', route: 'Mapa',
}

/** Proposta do assistente da partida: o que dá para confirmar e o que ficou de fora. */
export function saveProposalView(proposal) {
  if (!proposal) return null
  const rows = (proposal.changes || []).map((row, index) => ({
    key: `${index}-${row.label || row.kind || ''}`,
    ok: !row.error,
    tag: SAVE_KINDS[row.kind] || '',
    text: row.error || row.text || row.label || '',
  }))
  const changes = (proposal.changes || []).filter((row) => !row.error && row.change).map((row) => row.change)
  return { reply: proposal.reply || '', rows, changes, canApply: changes.length > 0 }
}
