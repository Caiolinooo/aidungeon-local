// Busca dos painéis do Diário (inventário, traços, poderes, missões): sem
// acento, sem caixa, e todas as palavras digitadas precisam aparecer.

export function foldText(value) {
  return String(value ?? '')
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim()
}

// true quando cada palavra de `query` aparece em algum dos campos.
export function matchesQuery(query, ...fields) {
  const words = foldText(query).split(' ').filter(Boolean)
  if (words.length === 0) return true
  const hay = fields.flat().map(foldText).filter(Boolean).join(' \u0001 ')
  return words.every((word) => hay.includes(word))
}

// Filtra `rows`; `fieldsOf(row)` devolve os textos onde procurar.
export function filterByQuery(rows, query, fieldsOf) {
  const list = Array.isArray(rows) ? rows : []
  if (!foldText(query)) return list
  return list.filter((row) => matchesQuery(query, ...[].concat(fieldsOf(row) ?? [])))
}

// Lista curta não precisa de busca: a caixa só aparece a partir daqui.
export const SEARCH_MIN = 6

export function needsSearch(count, query = '') {
  return Number(count) >= SEARCH_MIN || Boolean(foldText(query))
}
