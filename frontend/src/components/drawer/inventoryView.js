// Lógica pura do inventário do Diário: filtros por categoria e nível e a busca.

import { foldText, matchesQuery } from './listSearch.js'

// Nome que o jogador lê para as categorias do motor; as do autor saem como vieram.
const CATEGORY_LABEL = { weapon: 'Armas', armor: 'Armaduras', consumable: 'Consumíveis', tool: 'Ferramentas', misc: 'Outros' }

function info(itemInfo, name) {
  const row = itemInfo && typeof itemInfo === 'object' ? itemInfo[name] : null
  return row && typeof row === 'object' ? row : {}
}

function rows(inventory) {
  return Array.isArray(inventory) ? inventory.filter((row) => row && typeof row.name === 'string') : []
}

// Chips acima da lista: só categorias e níveis que existem no inventário, com
// a contagem. A cor vem das categorias do autor (`item_categories`).
export function inventoryFilters(inventory, itemInfo, categories) {
  const colors = new Map()
  const names = new Map()
  for (const row of Array.isArray(categories) ? categories : []) {
    if (!row || typeof row.name !== 'string') continue
    colors.set(foldText(row.name), typeof row.color === 'string' ? row.color : '')
    names.set(foldText(row.name), row.name)
  }
  const cats = new Map()
  const tiers = new Map()
  for (const row of rows(inventory)) {
    const meta = info(itemInfo, row.name)
    const cat = foldText(meta.category)
    if (cat) {
      const seen = cats.get(cat) || {
        id: cat,
        label: names.get(cat) || CATEGORY_LABEL[cat] || String(meta.category).trim(),
        color: colors.get(cat) || meta.category_color || '',
        count: 0,
      }
      seen.count += 1
      cats.set(cat, seen)
    }
    const tier = foldText(meta.tier)
    if (tier) {
      const seen = tiers.get(tier) || { id: tier, label: String(meta.tier).trim(), count: 0 }
      seen.count += 1
      tiers.set(tier, seen)
    }
  }
  return {
    // Com uma opção só, o chip não filtra nada: fica de fora.
    categories: cats.size > 1 ? [...cats.values()] : [],
    tiers: tiers.size > 1 ? [...tiers.values()] : [],
  }
}

export function filterInventory(inventory, itemInfo, { category = '', tier = '', query = '' } = {}) {
  return rows(inventory).filter((row) => {
    const meta = info(itemInfo, row.name)
    if (category && foldText(meta.category) !== category) return false
    if (tier && foldText(meta.tier) !== tier) return false
    return matchesQuery(query, row.name, meta.description, meta.text, meta.category, meta.tier, row.equipped)
  })
}
