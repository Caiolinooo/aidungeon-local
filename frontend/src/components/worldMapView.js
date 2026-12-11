// Geometria do território do mapa. Funções puras: testadas com node --test.
// Tudo parte só do que o payload mostra (locais visíveis e a semente), então
// névoa, fronteira e terreno não carregam nada de um local escondido.

export const DEFAULT_SPACING = 10

export function pointOf(location) {
  const p = location?.position
  if (!p || !Number.isFinite(p.x) || !Number.isFinite(p.y)) return null
  return { x: p.x, y: p.y }
}

export function placed(locations) {
  return (locations || []).filter((loc) => pointOf(loc))
}

// Distância típica entre vizinhos visíveis: escala de marcador, névoa e terreno.
export function spacingOf(locations) {
  const pts = placed(locations).map(pointOf)
  if (pts.length < 2) return DEFAULT_SPACING
  const nearest = pts.map((a, i) => Math.min(...pts.filter((_, j) => j !== i).map((b) => Math.hypot(a.x - b.x, a.y - b.y))))
  nearest.sort((a, b) => a - b)
  const value = nearest[Math.floor(nearest.length / 2)]
  return value > 0.01 ? value : DEFAULT_SPACING
}

export function boundsOf(locations, pad = null) {
  const pts = placed(locations).map(pointOf)
  const spacing = spacingOf(locations)
  const margin = pad ?? spacing * 1.6
  if (!pts.length) return { x: -margin, y: -margin, w: margin * 2, h: margin * 2 }
  const xs = pts.map((p) => p.x)
  const ys = pts.map((p) => p.y)
  const minX = Math.min(...xs) - margin
  const minY = Math.min(...ys) - margin
  return { x: minX, y: minY, w: Math.max(...xs) + margin - minX, h: Math.max(...ys) + margin - minY }
}

// Ajusta a caixa à proporção da tela sem cortar nada.
export function fitView(bounds, aspect) {
  const a = aspect > 0 ? aspect : 1
  let { x, y, w, h } = bounds
  if (w / h > a) {
    const nh = w / a
    y -= (nh - h) / 2
    h = nh
  } else {
    const nw = h * a
    x -= (nw - w) / 2
    w = nw
  }
  return { x, y, w, h }
}

export function zoomView(view, factor, anchor = null) {
  const f = Math.min(8, Math.max(0.125, factor))
  const ax = anchor ? anchor.x : view.x + view.w / 2
  const ay = anchor ? anchor.y : view.y + view.h / 2
  return { x: ax - (ax - view.x) * f, y: ay - (ay - view.y) * f, w: view.w * f, h: view.h * f }
}

export function centerOn(view, point) {
  return { ...view, x: point.x - view.w / 2, y: point.y - view.h / 2 }
}

// Destinos alcançáveis do local atual por rota conhecida: {cardId: link}.
export function reachableFrom(current) {
  const out = {}
  for (const link of current?.links || []) {
    if (!link.hidden && link.to_card_id && !out[link.to_card_id]) out[link.to_card_id] = link
  }
  return out
}

// Rotas conhecidas para desenhar, sem duplicar ida e volta.
export function roadsOf(locations) {
  const byId = new Map(placed(locations).map((loc) => [loc.id, loc]))
  const seen = new Set()
  const roads = []
  for (const loc of byId.values()) {
    for (const link of loc.links || []) {
      if (link.hidden || !byId.has(link.to_card_id)) continue
      const key = [loc.id, link.to_card_id].sort().join('|')
      if (seen.has(key)) continue
      seen.add(key)
      roads.push({ key, fromId: loc.id, toId: link.to_card_id, from: pointOf(loc), to: pointOf(byId.get(link.to_card_id)), distance: link.distance_km ?? null })
    }
  }
  return roads
}

export function regionLabel(location) {
  const h = location?.hierarchy || {}
  return [h.world, h.region].filter(Boolean).join(' · ')
}

function cross(o, a, b) {
  return (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x)
}

export function convexHull(points) {
  const pts = [...points].sort((a, b) => a.x - b.x || a.y - b.y)
  if (pts.length < 3) return pts
  const lower = []
  for (const p of pts) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop()
    lower.push(p)
  }
  const upper = []
  for (const p of pts.slice().reverse()) {
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop()
    upper.push(p)
  }
  return lower.slice(0, -1).concat(upper.slice(0, -1))
}

// Fronteira de cada região: casco dos locais visíveis com uma folga.
// Só locais visíveis entram, então a fronteira cresce conforme o jogador descobre.
export function regionBorders(locations) {
  const spacing = spacingOf(locations)
  const pad = spacing * 0.75
  const groups = new Map()
  for (const loc of placed(locations)) {
    const label = regionLabel(loc)
    if (!label) continue
    if (!groups.has(label)) groups.set(label, [])
    groups.get(label).push(pointOf(loc))
  }
  const borders = []
  let index = 0
  for (const [label, pts] of groups) {
    const ring = []
    for (const p of pts) {
      for (let k = 0; k < 10; k += 1) {
        const angle = (k / 10) * Math.PI * 2
        ring.push({ x: p.x + Math.cos(angle) * pad, y: p.y + Math.sin(angle) * pad })
      }
    }
    const hull = convexHull(ring)
    const top = pts.reduce((best, p) => (p.y < best.y ? p : best), pts[0])
    borders.push({ label, hull, labelAt: { x: top.x, y: top.y - pad * 1.05 }, hue: hueOf(label), index })
    index += 1
  }
  return borders
}

export function hueOf(text) {
  let h = 2166136261
  for (const ch of String(text)) {
    h ^= ch.codePointAt(0)
    h = Math.imul(h, 16777619) >>> 0
  }
  return h % 360
}

function hash2(seed, i, j) {
  let h = (seed | 0) ^ Math.imul(i | 0, 374761393) ^ Math.imul(j | 0, 668265263)
  h = Math.imul(h ^ (h >>> 13), 1274126177)
  h ^= h >>> 16
  return (h >>> 0) / 4294967296
}

function smooth(t) {
  return t * t * (3 - 2 * t)
}

function valueNoise(seed, x, y) {
  const ix = Math.floor(x)
  const iy = Math.floor(y)
  const fx = smooth(x - ix)
  const fy = smooth(y - iy)
  const a = hash2(seed, ix, iy)
  const b = hash2(seed, ix + 1, iy)
  const c = hash2(seed, ix, iy + 1)
  const d = hash2(seed, ix + 1, iy + 1)
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy
}

export function elevation(seed, x, y, spacing) {
  const s = spacing * 3.2
  return valueNoise(seed, x / s, y / s) * 0.65 + valueNoise(seed + 911, x / (s / 2.3), y / (s / 2.3)) * 0.35
}

export function terrainKind(e) {
  if (e < 0.3) return 'water'
  if (e < 0.52) return 'plain'
  if (e < 0.68) return 'forest'
  if (e < 0.8) return 'hills'
  return 'mountain'
}

// Terreno desenhado: grade fixa no plano (não depende da câmera), então o
// mesmo ponto tem sempre o mesmo relevo. A densidade cai quando a área cresce.
export function terrainCells(seed, view, spacing, maxCells = 1400) {
  let cell = spacing * 0.9
  while ((view.w / cell) * (view.h / cell) > maxCells) cell *= 2
  const i0 = Math.floor(view.x / cell) - 1
  const j0 = Math.floor(view.y / cell) - 1
  const i1 = Math.ceil((view.x + view.w) / cell) + 1
  const j1 = Math.ceil((view.y + view.h) / cell) + 1
  const cells = []
  for (let i = i0; i <= i1; i += 1) {
    for (let j = j0; j <= j1; j += 1) {
      const jx = (hash2(seed + 17, i, j) - 0.5) * cell * 0.6
      const jy = (hash2(seed + 29, i, j) - 0.5) * cell * 0.6
      const x = (i + 0.5) * cell + jx
      const y = (j + 0.5) * cell + jy
      const e = elevation(seed, x, y, spacing)
      cells.push({ key: `${i}:${j}`, x, y, size: cell, kind: terrainKind(e), e })
    }
  }
  return cells
}

// Próximo local na direção da seta, para navegar o mapa pelo teclado.
export function neighborInDirection(locations, fromId, direction) {
  const all = placed(locations)
  const from = all.find((loc) => loc.id === fromId)
  if (!from) return all[0]?.id || null
  const vec = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[direction]
  if (!vec) return null
  const a = pointOf(from)
  let best = null
  let bestScore = Infinity
  for (const loc of all) {
    if (loc.id === fromId) continue
    const p = pointOf(loc)
    const dx = p.x - a.x
    const dy = p.y - a.y
    const along = dx * vec[0] + dy * vec[1]
    if (along <= 0) continue
    const across = Math.abs(dx * vec[1] - dy * vec[0])
    const score = along + across * 2
    if (score < bestScore) {
      bestScore = score
      best = loc.id
    }
  }
  return best
}

// Faixa de nível da região, do jeito que o mapa mostra: "Nv 1–3" ou "Nv 5".
export function levelLabel(location) {
  const range = location?.level_range
  if (!Array.isArray(range) || range.length !== 2) return ''
  const [low, high] = range.map((v) => Math.round(Number(v)))
  if (!Number.isFinite(low) || !Number.isFinite(high) || low < 1) return ''
  return low === high ? `Nv ${low}` : `Nv ${Math.min(low, high)}–${Math.max(low, high)}`
}

// Pontos de viagem que dá para usar agora: o grupo está num ponto e o destino é
// outro ponto já descoberto (visível no mapa), de reino conhecido e sem rota
// direta daqui (com rota, o botão normal de viajar já serve).
export function travelPointsFrom(current, locations, reachable = {}) {
  if (!current?.travel_point) return []
  return (locations || []).filter((loc) => (
    loc.travel_point && loc.id !== current.id && !loc.locked && !reachable[loc.id]
  ))
}

// Reinos do mundo para o painel: abertos primeiro, depois os fechados.
// Reino fechado não mostra a descrição (o jogador ainda não o conhece).
export function realmRows(realms) {
  const rows = (Array.isArray(realms) ? realms : [])
    .filter((row) => row && typeof row.name === 'string' && row.name.trim())
    .map((row) => ({
      name: row.name.trim(),
      known: row.known !== false,
      description: row.known !== false ? String(row.description || '') : '',
    }))
  return [...rows.filter((row) => row.known), ...rows.filter((row) => !row.known)]
}

export function realmSummary(realms) {
  const rows = realmRows(realms)
  if (!rows.length) return ''
  return `${rows.filter((row) => row.known).length} de ${rows.length} reinos abertos`
}

// O que a viagem pelo mapa manda ao servidor: destino conhecido ou saída na névoa.
export function travelRequest(target) {
  if (target?.linkId) return { link_id: String(target.linkId) }
  if (target?.cardId) return { card_id: String(target.cardId) }
  return null
}

// Por que a viagem não pode sair agora (texto para o jogador), ou '' se pode.
// Mesmas travas de uma ação: personagem, fim da história, rodada, vez, narração.
export function travelBlocker({ needsCharacter, adventureOver, coopActive, turnBlocked, generating } = {}) {
  if (needsCharacter) return 'Crie seu personagem antes de viajar.'
  if (adventureOver) return 'A história terminou: não dá para viajar.'
  if (coopActive) return 'Rodada simultânea aberta: combine a viagem na sua intenção da rodada.'
  if (turnBlocked) return 'Espere a sua vez para viajar.'
  if (generating) return 'Espere a narração terminar para viajar.'
  return ''
}

// ---- Ilustração do lugar escolhida pelo dono (arquivo ou galeria) ----
export const ART_MAX_BYTES = 8 * 1024 * 1024
const ART_TYPES = ['image/png', 'image/jpeg', 'image/webp']

// Por que este arquivo não serve de ilustração (texto para o dono), ou '' se serve.
export function artFileProblem(file) {
  if (!file) return 'Escolha um arquivo de imagem.'
  const type = String(file.type || '').toLowerCase()
  const named = /\.(png|jpe?g|webp)$/i.test(String(file.name || ''))
  if (type ? !ART_TYPES.includes(type) : !named) return 'Envie uma imagem PNG, JPEG ou WebP.'
  if (!(file.size > 0)) return 'O arquivo está vazio.'
  if (file.size > ART_MAX_BYTES) return 'A imagem passa de 8 MB.'
  return ''
}
