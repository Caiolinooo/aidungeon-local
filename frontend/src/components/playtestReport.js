const STATUS = {
  hidden: 'oculta', planned: 'planejada', available: 'disponível',
  accepted: 'aceita', completed: 'concluída', failed: 'falhou',
}

/** 'idle' | 'running' | 'done' | 'failed' a partir do último teste automático. */
export function runState(run) {
  if (!run) return 'idle'
  if (run.status === 'pending' || run.status === 'running' || run.status === 'preparing') return 'running'
  if (run.status === 'done' && run.report) return 'done'
  return 'failed'
}

/** Linhas do roteiro: uma ação por linha, sem vazias. */
export function scriptLines(text) {
  return String(text || '').split('\n').map((line) => line.trim()).filter(Boolean).slice(0, 12)
}

/**
 * Relatório do testador em linhas prontas para a tela:
 * { headline, tone, triggers: [{id, text, hit}], quests: [{id, text, hit}], errors: [texto] }.
 */
export function reportView(report) {
  if (!report) return null
  const triggers = (report.triggers || []).map((row) => ({
    id: row.id,
    hit: !!row.fired,
    text: `${row.label || row.id} — ${
      row.fired ? `disparou no turno ${row.turn}` : (row.already_fired ? 'já tinha disparado antes do teste' : 'não disparou')
    }`,
  }))
  const quests = (report.quests || []).map((row) => {
    const progress = row.progress && row.progress.target > 1 ? ` (${row.progress.value}/${row.progress.target})` : ''
    const to = STATUS[row.to] || row.to || '—'
    let text = `${row.title || row.id} — parada em "${to}"${progress}`
    if (row.advanced) {
      text = row.from && row.from !== row.to
        ? `${row.title || row.id} — ${STATUS[row.from] || row.from} → ${to}${progress}, turno ${row.turn}`
        : `${row.title || row.id} — avançou no turno ${row.turn}${progress}`
    }
    return { id: row.id, hit: !!row.advanced, text }
  })
  const errors = (report.errors || []).map((row) => `Turno ${row.turn}: ${row.message}`)
  const fired = triggers.filter((row) => row.hit).length
  const moved = quests.filter((row) => row.hit).length
  const parts = [
    `${report.turns_played} de ${report.turns_requested} turnos`,
    `${fired} de ${triggers.length} gatilhos`,
    `${moved} de ${quests.length} missões`,
  ]
  if (errors.length) parts.push(`${errors.length} ${errors.length === 1 ? 'erro' : 'erros'}`)
  if (report.ended) parts.push('a história terminou')
  return { headline: parts.join(' · '), tone: errors.length ? 'danger' : 'ok', triggers, quests, errors }
}
