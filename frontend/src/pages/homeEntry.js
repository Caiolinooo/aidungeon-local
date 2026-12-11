// Dados da tela inicial: mundos que o jogador pode começar e aventuras para
// continuar. Só reorganiza o que /api/scenarios, /api/publications e
// /api/adventures já devolvem — nada aqui inventa conteúdo para os cards.

/** Mesma regra do Catálogo: só URL http(s) ou caminho do próprio servidor. */
export function coverSrc(value) {
  const text = String(value || '').trim()
  if (/^https?:\/\//i.test(text) || (text.startsWith('/') && !text.startsWith('//'))) return text
  return ''
}

export function campaignCover(adventure, publications = []) {
  if (!adventure) return ''
  const publication = publications.find(p => p.id === adventure.publication_id) ||
    publications.find(p => p.kind === 'scenario' && p.source_id && p.source_id === adventure.scenario_id)
  return coverSrc(publication?.cover_image)
}

/** Espelha access.can_manage do backend: dono ou admin; sem sessão, ninguém. */
export function canManage(session, owner) {
  if (!session) return false
  if (session.admin) return true
  return Boolean(owner) && owner === session.user
}

function newest(a, b) {
  return String(b || '').localeCompare(String(a || ''))
}

function startsCount(source) {
  const starts = Array.isArray(source?.story_starts)
    ? source.story_starts.filter((item) => item && String(item.title || '').trim() && String(item.text || '').trim())
    : []
  if (starts.length) return starts.length
  return String(source?.opening_text || '').trim() ? 1 : 0
}

/**
 * Lista única de mundos para a Home.
 * - Cenários da biblioteca local primeiro (fluxo nativo de personagem/início).
 * - A capa de um cenário vem da publicação dele, quando houver uma com capa.
 * - Publicações de cenário cuja origem não está na biblioteca entram depois,
 *   jogadas pelo snapshot publicado.
 */
export function worldsForHome({ scenarios = [], publications = [], session = null } = {}) {
  const scenarioPubs = (publications || []).filter((pub) => pub && pub.kind === 'scenario')
  const coverBySource = new Map()
  for (const pub of [...scenarioPubs].sort((a, b) => newest(a.updated_at, b.updated_at))) {
    const cover = coverSrc(pub.cover_image)
    if (cover && !coverBySource.has(pub.source_id)) coverBySource.set(pub.source_id, cover)
  }
  const localIds = new Set()
  const worlds = []
  for (const s of scenarios || []) {
    if (!s?.id) continue
    localIds.add(s.id)
    const summary = s.world_summary || null
    worlds.push({
      key: `scenario:${s.id}`,
      kind: 'scenario',
      id: s.id,
      title: s.title || 'Sem título',
      description: s.description || '',
      tags: Array.isArray(s.tags) ? s.tags : [],
      // Sem publicação com capa, vale a capa do próprio cenário (pacote restaurado, cópia).
      cover: coverBySource.get(s.id) || coverSrc(s.cover_image),
      hasWorld: Boolean(s.has_world),
      starts: startsCount(s),
      premade: summary?.premade?.length || 0,
      modes: summary?.mode_options?.length || 0,
      owner: s.owner || '',
      canManage: canManage(session, s.owner),
      updatedAt: s.updated_at || s.created_at || '',
      scenario: s,
    })
  }
  for (const pub of scenarioPubs) {
    if (!pub.id || localIds.has(pub.source_id)) continue
    worlds.push({
      key: `publication:${pub.id}`,
      kind: 'publication',
      id: pub.id,
      title: pub.title || 'Sem título',
      description: pub.description || '',
      tags: Array.isArray(pub.tags) ? pub.tags : [],
      cover: coverSrc(pub.cover_image),
      hasWorld: Boolean(pub.has_world),
      starts: null,
      premade: null,
      modes: null,
      owner: pub.owner || '',
      canManage: false,
      updatedAt: pub.updated_at || '',
      likes: Number(pub.like_count || 0),
      version: pub.latest_version,
      publication: pub,
    })
  }
  return worlds
}

/** Aventuras da mais recente para a mais antiga; a primeira vira destaque. */
export function adventuresByRecent(adventures = []) {
  return [...(adventures || [])].sort((a, b) => newest(a.updated_at, b.updated_at))
}

/** Minúsculas sem acento, para filtrar "farol" e achar "Faróis". */
export function foldText(value) {
  return String(value || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
}

export const ADVENTURE_SORTS = [
  { id: 'recent', label: 'Recentes' },
  { id: 'actions', label: 'Mais ações' },
  { id: 'name', label: 'Nome' },
]

/**
 * Lista de saves como a Home mostra: filtro por texto (título, descrição,
 * último trecho e tags) e ordem escolhida. Empates caem na mais recente.
 */
export function arrangeAdventures(adventures = [], { sort = 'recent', query = '' } = {}) {
  const needle = foldText(query).trim()
  const rows = (adventures || []).filter((a) => {
    if (!needle) return true
    const haystack = [a.title, a.description, a.last_excerpt, ...(Array.isArray(a.tags) ? a.tags : [])]
    return haystack.some((part) => foldText(part).includes(needle))
  })
  const byRecent = (a, b) => newest(a.updated_at, b.updated_at)
  if (sort === 'actions') {
    return rows.sort((a, b) => (Number(b.action_count) || 0) - (Number(a.action_count) || 0) || byRecent(a, b))
  }
  if (sort === 'name') {
    return rows.sort((a, b) =>
      foldText(a.title).localeCompare(foldText(b.title), 'pt-BR', { numeric: true }) || byRecent(a, b))
  }
  return rows.sort(byRecent)
}

/** Lixeira filtrada por título, na ordem que o backend mandou (apagada por último primeiro). */
export function filterTrash(items = [], query = '') {
  const needle = foldText(query).trim()
  return (items || []).filter((item) => !needle || foldText(item.title).includes(needle))
}

/** Dias que faltam para a lixeira apagar de vez (0 = hoje). */
export function daysUntilPurge(purgeAt, now = Date.now()) {
  const when = Date.parse(purgeAt || '')
  if (Number.isNaN(when)) return null
  return Math.max(0, Math.ceil((when - now) / 86_400_000))
}

export function purgeLabel(purgeAt, now = Date.now()) {
  const days = daysUntilPurge(purgeAt, now)
  if (days === null) return ''
  if (days === 0) return 'some hoje'
  return days === 1 ? 'some amanhã' : `some em ${days} dias`
}

/**
 * Mundos originais para a faixa "Comece por aqui": cruza o que o backend diz
 * que é original (/api/starter-worlds) com os mundos já montados para a Home,
 * na ordem do backend. O cenário da biblioteca vence a publicação.
 */
export function starterStrip(worlds = [], starters = []) {
  const byKey = new Map((worlds || []).map((world) => [world.key, world]))
  const out = []
  for (const row of starters || []) {
    const world = (row?.scenario_id && byKey.get(`scenario:${row.scenario_id}`)) ||
      (row?.publication_id && byKey.get(`publication:${row.publication_id}`))
    if (world && !out.includes(world)) out.push(world)
  }
  return out
}

/** "3,5 h" / "40 min" a partir das horas estimadas pelo backend. */
export function hoursLabel(hours) {
  const value = Number(hours) || 0
  if (value <= 0) return '0 min'
  if (value < 1) return `${Math.max(1, Math.round(value * 60))} min`
  return `${value.toLocaleString('pt-BR', { maximumFractionDigits: 1 })} h`
}

/** Arte própria de capa ausente: gradiente estável derivado do texto. */
export function fallbackArt(seed) {
  let hash = 0
  for (const ch of String(seed || '')) hash = (hash * 31 + ch.codePointAt(0)) >>> 0
  const hue = hash % 360
  const hue2 = (hue + 40 + (hash >> 9) % 80) % 360
  return `radial-gradient(120% 90% at 15% 10%, hsl(${hue} 45% 34% / 0.95), transparent 60%),` +
    `radial-gradient(90% 80% at 90% 100%, hsl(${hue2} 50% 26% / 0.9), transparent 65%),` +
    `linear-gradient(160deg, hsl(${hue} 30% 14%), hsl(${hue2} 35% 9%))`
}

export function initialOf(title) {
  const ch = String(title || '').trim().match(/\p{L}|\p{N}/u)
  return ch ? ch[0].toUpperCase() : '✦'
}

/**
 * Números do cartão "Minha atividade". Conta sem nada jogado nem criado não
 * mostra o cartão (lista vazia).
 */
export function activityTiles(stats) {
  if (!stats) return []
  const turns = Number(stats.turns) || 0
  const adventures = Number(stats.adventures) || 0
  const tables = Number(stats.shared_tables) || 0
  const worlds = Number(stats.worlds_created) || 0
  if (!turns && !adventures && !tables && !worlds) return []
  const count = (value) => value.toLocaleString('pt-BR')
  return [
    { label: turns === 1 ? 'turno jogado' : 'turnos jogados', value: count(turns) },
    {
      label: adventures === 1 ? 'aventura' : 'aventuras',
      value: count(adventures),
      hint: tables ? `+ ${count(tables)} ${tables === 1 ? 'mesa de outro anfitrião' : 'mesas de outros anfitriões'}` : '',
    },
    { label: worlds === 1 ? 'mundo criado' : 'mundos criados', value: count(worlds) },
    { label: 'de jogo (estimado)', value: hoursLabel(stats.hours), hint: 'pelos horários dos turnos' },
  ]
}
