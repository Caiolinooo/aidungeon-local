// Busca global (Ctrl+K): agrupar resultados, andar com o teclado e saber para
// onde cada resultado leva. Sem React aqui, para dar para testar com node --test.

/** Qualquer botão da interface abre a paleta com window.dispatchEvent(new Event(SEARCH_EVENT)). */
export const SEARCH_EVENT = 'aidl:open-search'

export const SEARCH_KINDS = [
  { kind: 'adventure', label: 'Minhas aventuras' },
  { kind: 'scenario', label: 'Mundos' },
  { kind: 'publication', label: 'Publicações' },
  { kind: 'mod', label: 'Mods' },
]

export function isSearchShortcut(event) {
  if (!event || event.altKey || event.shiftKey) return false
  return Boolean(event.ctrlKey || event.metaKey) && String(event.key || '').toLowerCase() === 'k'
}

/**
 * Resultados em grupos fixos (aventuras, mundos, publicações, mods). Cada item
 * ganha `index`, a posição na lista corrida que as setas percorrem.
 */
export function groupResults(results = []) {
  const groups = []
  let index = 0
  for (const { kind, label } of SEARCH_KINDS) {
    const items = (results || []).filter((row) => row && row.kind === kind && row.id)
    if (!items.length) continue
    groups.push({ kind, label, items: items.map((row) => ({ ...row, index: index++ })) })
  }
  return groups
}

export function flatResults(groups = []) {
  return (groups || []).flatMap((group) => group.items)
}

/** Seta para baixo/cima dando a volta; sem resultados fica em -1. */
export function moveIndex(current, delta, total) {
  if (!total || total < 1) return -1
  if (current < 0 || current >= total) return delta < 0 ? total - 1 : 0
  return (current + delta + total) % total
}

/** Rota que abre o resultado. */
export function resultTarget(item) {
  const id = encodeURIComponent(item?.id || '')
  if (!id) return '/'
  if (item.kind === 'adventure') return `/play/${id}`
  if (item.kind === 'scenario') return `/?scenario=${id}`
  if (item.kind === 'publication') return `/?publication=${id}`
  if (item.kind === 'mod') return `/catalog/mods?mod=${id}`
  return '/'
}

/** Linha de apoio sob o título: descrição, ou de quem é. */
export function resultHint(item, viewer = '') {
  const description = String(item?.description || '').trim()
  if (description) return description
  const owner = String(item?.owner || '')
  return owner && owner !== viewer ? `de ${owner}` : ''
}
