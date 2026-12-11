/** "agora", "há 5 min", "há 3 h", "há 2 dias" a partir de um ISO-8601. */
export function ago(iso, now = Date.now()) {
  const then = Date.parse(iso || '')
  if (Number.isNaN(then)) return ''
  const minutes = Math.max(0, Math.round((now - then) / 60000))
  if (minutes < 1) return 'agora'
  if (minutes < 60) return `há ${minutes} min`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `há ${hours} h`
  const days = Math.round(hours / 24)
  return `há ${days} ${days === 1 ? 'dia' : 'dias'}`
}

/**
 * Linhas da lista "Edições recentes":
 * [{id, label, detail, state: 'open'|'undone'|'blocked', hint}].
 * `hint` explica por que o Desfazer não aparece.
 */
export function editRows(edits, now = Date.now()) {
  return (Array.isArray(edits) ? edits : []).map((edit) => {
    const state = edit.undone_at ? 'undone' : (edit.can_undo ? 'open' : 'blocked')
    const parts = [ago(edit.created_at, now), edit.actor, (edit.fields || []).slice(0, 3).join(', ')]
    return {
      id: edit.id,
      label: edit.label || 'Edição',
      detail: parts.filter(Boolean).join(' · '),
      state,
      hint: state === 'undone' ? 'Desfeita' : (state === 'blocked' ? edit.blocked || 'Mudou de novo depois.' : ''),
    }
  })
}
