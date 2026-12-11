// Galeria pessoal: filtros, agrupamento e textos. Sem DOM, para testar em Node.

export const KIND_FILTERS = [
  { id: '', label: 'Tudo' },
  { id: 'scene', label: 'Cenas' },
  { id: 'backdrop', label: 'Cenários' },
  { id: 'portrait', label: 'Retratos' },
  { id: 'location', label: 'Locais' },
  { id: 'item', label: 'Itens' },
]

const KIND_LABEL = { scene: 'Cena', backdrop: 'Cenário', portrait: 'Retrato', location: 'Local', item: 'Item' }

export function kindLabel(kind) {
  return KIND_LABEL[kind] || 'Imagem'
}

// Aventuras na ordem em que a API devolveu, cada uma com as suas imagens.
export function groupByAdventure(items) {
  const groups = []
  const byId = new Map()
  for (const item of items || []) {
    let group = byId.get(item.adventure_id)
    if (!group) {
      group = { id: item.adventure_id, title: item.adventure_title || 'Aventura sem título', items: [] }
      byId.set(item.adventure_id, group)
      groups.push(group)
    }
    group.items.push(item)
  }
  return groups
}

export function cleanCollection(name) {
  return String(name || '').trim().replace(/\s+/g, ' ').slice(0, 60)
}

// Parâmetros de GET /api/images a partir do estado dos filtros da página.
export function searchParams({ q = '', kind = '', scope = 'all', collection = '', adventureId = '' } = {}) {
  const params = { q: q.trim(), kind, adventureId }
  if (scope === 'favorites') params.favorite = true
  if (scope === 'collection' && cleanCollection(collection)) params.collection = cleanCollection(collection)
  return params
}

export function emptyText({ q = '', kind = '', scope = 'all' } = {}) {
  if (q.trim()) return `Nada encontrado para “${q.trim()}”.`
  if (scope === 'favorites') return 'Você ainda não marcou nenhuma favorita.'
  if (scope === 'collection') return 'Esta coleção está vazia.'
  if (kind) return 'Nenhuma imagem deste tipo ainda.'
  return 'Suas aventuras ainda não têm imagens. Elas aparecem aqui conforme você joga.'
}

export function countText(shown, total) {
  if (!total) return ''
  if (shown >= total) return total === 1 ? '1 imagem' : `${total} imagens`
  return `${shown} de ${total} imagens`
}

// Lote "gerar retratos que faltam": texto e fração para a barra.
export function portraitProgressView(progress) {
  if (!progress) return { text: '', fraction: 0, busy: false, canQueue: false }
  const total = Number(progress.characters) || 0
  const done = Number(progress.with_portrait) || 0
  const missing = Number(progress.missing) || 0
  const active = Number(progress.active) || 0
  const failed = Number(progress.failed) || 0
  const fraction = total > 0 ? Math.min(1, done / total) : 0
  if (total === 0) return { text: 'Esta aventura não tem personagens.', fraction: 0, busy: false, canQueue: false }
  if (active > 0) {
    return { text: `Gerando retratos: ${done} de ${total} prontos.`, fraction, busy: true, canQueue: false }
  }
  if (missing === 0) return { text: `Todos os ${total} personagens têm retrato.`, fraction: 1, busy: false, canQueue: false }
  const tail = failed > 0 ? ` ${failed === 1 ? '1 falhou' : `${failed} falharam`} na última tentativa.` : ''
  return {
    text: `${missing === 1 ? 'Falta 1 retrato' : `Faltam ${missing} retratos`} de ${total}.${tail}`,
    fraction,
    busy: false,
    canQueue: true,
  }
}

function slug(text) {
  return String(text || '')
    .normalize('NFD').replace(/[̀-ͯ]/g, '')
    .toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
}

export function downloadName(item, mime = 'image/png') {
  const ext = mime.includes('jpeg') ? 'jpg' : mime.includes('webp') ? 'webp' : 'png'
  const base = [slug(item?.adventure_title), slug(item?.label) || slug(kindLabel(item?.kind))]
    .filter(Boolean).join('-') || 'imagem'
  return `${base}-${String(item?.id || '').slice(0, 6)}.${ext}`
}

// Depois de marcar/desmarcar: a mesma lista com a imagem atualizada.
export function applyMark(items, marked) {
  return (items || []).map((item) => (
    item.id === marked.id ? { ...item, favorite: marked.favorite, collections: marked.collections } : item
  ))
}

export function playLink(item) {
  return item?.adventure_id ? `/play/${item.adventure_id}` : '/'
}
