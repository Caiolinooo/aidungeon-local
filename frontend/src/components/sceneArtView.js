// Faixa "versões" da arte de cena: o que mostrar a partir do estado que
// GET /adventures/{id}/scene-art/{assinatura} devolve. Sem DOM, para testar.

// Mais antiga é a 1; a API devolve da mais nova para a mais antiga.
export function versionItems(state) {
  const rows = Array.isArray(state?.versions) ? state.versions : []
  const total = rows.length
  return rows.map((row, index) => ({
    id: row.id,
    number: total - index,
    label: `Versão ${total - index}`,
    current: row.id === state.current_id,
    previous: row.id === state.previous_id,
  }))
}

export function versionsSummary(state) {
  const total = Array.isArray(state?.versions) ? state.versions.length : 0
  if (state?.pending) return 'Pintando outra versão…'
  if (total === 0) return 'Esta cena ainda não tem pintura.'
  if (total === 1) return 'Só existe esta versão.'
  const current = versionItems(state).find((item) => item.current)
  return `Mostrando a ${current ? current.label.toLowerCase() : 'mais recente'} de ${total}.`
}

export function canRestore(state) {
  return Boolean(state?.previous_id) && !state?.pending
}

export function canGenerate(state, { imagesEnabled = true } = {}) {
  const total = Array.isArray(state?.versions) ? state.versions.length : 0
  return imagesEnabled && total > 0 && !state?.pending
}

export function chipLabel(state) {
  const total = Array.isArray(state?.versions) ? state.versions.length : 0
  if (state?.pending) return 'Versões · pintando…'
  return total > 1 ? `Versões (${total})` : 'Versões'
}

// A pintura nova chegou: o job sumiu ou a atual mudou.
export function finishedPainting(before, after) {
  if (!before?.pending) return false
  return !after?.pending
}
