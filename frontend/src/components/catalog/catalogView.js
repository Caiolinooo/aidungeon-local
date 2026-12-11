// Lógica pura do catálogo: rótulos, filtros e o que o cartão mostra.
// Sem React e sem fetch, para testar com `node --test`.

export const SORTS = [
  { value: 'new', label: 'Novos' },
  { value: 'likes', label: 'Mais curtidos' },
  { value: 'plays', label: 'Mais jogados' },
  { value: 'updated', label: 'Atualizados' },
]

export const RATINGS = [
  { value: 'livre', label: 'Livre' },
  { value: '12', label: '12 anos' },
  { value: '16', label: '16 anos' },
  { value: '18', label: '18 anos' },
]

export const VISIBILITIES = [
  { value: 'public', label: 'Público no servidor', hint: 'Aparece no catálogo para todas as contas daqui.' },
  { value: 'unlisted', label: 'Só pelo link', hint: 'Fica fora do catálogo; abre para quem recebe o link.' },
  { value: 'private', label: 'Privado', hint: 'Só você vê e joga.' },
]

export const EMPTY_FILTERS = Object.freeze({
  q: '', tags: [], sort: 'new', maxRating: '', mods: false, bookmarked: false,
  following: false, author: '',
})

export function ratingLabel(value) {
  return RATINGS.find((row) => row.value === String(value))?.label || 'Livre'
}

export function visibilityLabel(value) {
  return VISIBILITIES.find((row) => row.value === value)?.label || 'Público no servidor'
}

// "até 16" → 'livre,12,16'. Sem limite (ou 18) não filtra.
export function ratingsUpTo(max) {
  const index = RATINGS.findIndex((row) => row.value === String(max))
  if (index < 0 || index === RATINGS.length - 1) return ''
  return RATINGS.slice(0, index + 1).map((row) => row.value).join(',')
}

export function parseTags(text) {
  const seen = new Set()
  const out = []
  for (const part of String(text || '').split(',')) {
    const tag = part.trim().replace(/\s+/g, ' ')
    const key = tag.toLocaleLowerCase('pt-BR')
    if (!tag || seen.has(key)) continue
    seen.add(key)
    out.push(tag)
  }
  return out
}

export function toggleTag(tags, tag) {
  const key = String(tag || '').trim().toLocaleLowerCase('pt-BR')
  if (!key) return [...(tags || [])]
  const has = (tags || []).some((item) => item.toLocaleLowerCase('pt-BR') === key)
  return has
    ? tags.filter((item) => item.toLocaleLowerCase('pt-BR') !== key)
    : [...(tags || []), String(tag).trim()]
}

// Filtros da tela → parâmetros de GET /api/publications.
export function listParams(filters = {}) {
  const f = { ...EMPTY_FILTERS, ...filters }
  return {
    q: String(f.q || '').trim(),
    tags: (f.tags || []).join(','),
    sort: SORTS.some((row) => row.value === f.sort) ? f.sort : 'new',
    rating: ratingsUpTo(f.maxRating),
    author: String(f.author || '').trim(),
    mods: Boolean(f.mods),
    bookmarked: Boolean(f.bookmarked),
    following: Boolean(f.following),
  }
}

export function activeFilterCount(filters = {}) {
  const f = { ...EMPTY_FILTERS, ...filters }
  return [f.q.trim(), f.tags.length, ratingsUpTo(f.maxRating), f.mods, f.bookmarked,
    f.following, f.author].filter(Boolean).length
}

export function plural(count, one, many) {
  const n = Number(count) || 0
  return `${n} ${n === 1 ? one : many}`
}

export function ratingText(average, count) {
  if (!count || average == null) return 'Sem notas'
  return `${Number(average).toFixed(1).replace('.', ',')} ★ (${count})`
}

export function cardStats(item = {}) {
  return [
    plural(item.play_count, 'partida', 'partidas'),
    plural(item.like_count, 'curtida', 'curtidas'),
    item.remix_count ? plural(item.remix_count, 'remix', 'remixes') : '',
  ].filter(Boolean)
}

// Selos do cartão. `tone`: accent | warn | muted.
export function cardBadges(item = {}) {
  const badges = []
  if (item.status === 'unpublished') badges.push({ label: 'Despublicado', tone: 'warn' })
  if (item.visibility === 'private') badges.push({ label: 'Privado', tone: 'warn' })
  if (item.visibility === 'unlisted') badges.push({ label: 'Só pelo link', tone: 'warn' })
  if (item.has_world) badges.push({ label: 'Mundo', tone: 'accent' })
  if (item.has_mods) badges.push({ label: 'Com mods', tone: 'accent' })
  if (item.content_rating && item.content_rating !== 'livre') {
    badges.push({ label: ratingLabel(item.content_rating), tone: 'muted' })
  }
  if (item.remixable === false) badges.push({ label: 'Sem remix', tone: 'muted' })
  return badges
}

export function timeAgo(iso, now = Date.now()) {
  const then = new Date(iso).getTime()
  if (!iso || Number.isNaN(then)) return ''
  const days = Math.floor((Number(now) - then) / 86400000)
  if (days <= 0) return 'hoje'
  if (days === 1) return 'ontem'
  if (days < 30) return `há ${days} dias`
  const months = Math.floor(days / 30)
  if (months < 12) return months === 1 ? 'há 1 mês' : `há ${months} meses`
  const years = Math.floor(days / 365)
  return years <= 1 ? 'há 1 ano' : `há ${years} anos`
}

export function percent(ratio) {
  return `${Math.round((Number(ratio) || 0) * 100)}%`
}

// Controles que mudaram entre o que está salvo e o formulário (corpo do PATCH).
export function controlsPatch(saved = {}, form = {}) {
  const out = {}
  for (const key of ['status', 'visibility', 'content_rating']) {
    if (form[key] != null && form[key] !== saved[key]) out[key] = form[key]
  }
  for (const key of ['remixable', 'pinned']) {
    if (form[key] != null && Boolean(form[key]) !== Boolean(saved[key])) out[key] = Boolean(form[key])
  }
  if (form.long_description != null
      && String(form.long_description).trim() !== String(saved.long_description || '').trim()) {
    out.long_description = String(form.long_description).trim()
  }
  return out
}

// Cartão de prévia a partir do formulário de publicar.
export function previewItem(form = {}, base = {}) {
  return {
    id: base.id || 'preview',
    kind: base.kind || 'adventure',
    owner: base.owner || '',
    title: String(form.title || '').trim() || 'Sem título',
    description: String(form.description || '').trim(),
    cover_image: String(form.cover_image || '').trim() || base.cover_image || '',
    tags: Array.isArray(form.tags) ? form.tags : parseTags(form.tags),
    latest_version: base.latest_version || 1,
    like_count: base.like_count || 0,
    play_count: base.play_count || 0,
    remix_count: base.remix_count || 0,
    rating_avg: base.rating_avg ?? null,
    rating_count: base.rating_count || 0,
    has_world: Boolean(base.has_world),
    has_mods: Boolean(base.has_mods),
    status: form.status || 'published',
    visibility: form.visibility || 'public',
    content_rating: form.content_rating || 'livre',
    remixable: form.remixable !== false,
  }
}

export function coverSrc(value) {
  const text = String(value || '')
  if (/^https?:\/\//i.test(text) || text.startsWith('/')) return text
  return ''
}

// Link de uma publicação (é este o link do "só pelo link").
export function publicationPath(id) {
  return `/catalog?pub=${encodeURIComponent(id)}`
}

export function profilePath(name) {
  return `/u/${encodeURIComponent(name)}`
}

// Só nota de 1 a 5 inteira; o resto vira 0 (botão de enviar fica desligado).
export function cleanRating(value) {
  const n = Number(value)
  return Number.isInteger(n) && n >= 1 && n <= 5 ? n : 0
}
