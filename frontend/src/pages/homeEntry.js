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
      cover: coverBySource.get(s.id) || '',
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
