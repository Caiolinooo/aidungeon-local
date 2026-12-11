// Lógica pura do cartão de evolução (LevelUpCard): quando abrir, quantos
// pontos faltam gastar e o que o jogador pode escolher.

// Evento de janela que reabre o cartão (botão "Evoluir" da ficha no Diário).
export const LEVEL_UP_EVENT = 'aidl:level-up'

const ABILITY_LABEL = { str: 'FOR', dex: 'DES', con: 'CON', int: 'INT', wis: 'SAB', cha: 'CAR' }

function int(value) {
  const n = Number(value)
  return Number.isFinite(n) ? Math.trunc(n) : null
}

function fold(value) {
  return String(value ?? '').trim().toLowerCase()
}

// Efeito "subiu de nível" no resultado de um turno, ou null.
export function levelEffect(rules) {
  const effects = Array.isArray(rules?.effects) ? rules.effects : []
  return effects.find((row) => row && row.kind === 'level') || null
}

// Pontos de atributo e escolhas de traço que a HUD diz estarem sem gastar.
export function pendingPoints(hud) {
  const points = hud?.actor?.points
  const attribute = Math.max(0, int(points?.attribute) || 0)
  const trait = Math.max(0, int(points?.trait) || 0)
  return { attribute, trait, total: attribute + trait }
}

// Decide se o cartão abre sozinho. `memory` guarda o último nível visto e os
// turnos já tratados; `chips` são os resultados ao vivo por id de ação.
// Abre quando um turno novo trouxe o efeito de nível e o nível do PRÓPRIO
// personagem subiu (na mesa compartilhada, o nível de outro jogador não abre).
export function levelUpStep(memory, chips, hud) {
  const prev = memory && typeof memory === 'object' ? memory : { level: null, handled: {} }
  const level = int(hud?.actor?.level)
  if (level == null) return { memory: prev, open: false }
  const hudTurn = int(hud?.turn) ?? 0
  const handled = { ...(prev.handled || {}) }
  let fresh = false
  for (const [key, chip] of Object.entries(chips && typeof chips === 'object' ? chips : {})) {
    if (handled[key] || !levelEffect(chip)) continue
    // A HUD ainda é a de antes deste turno: espera a próxima leitura.
    const turn = int(chip.turn)
    if (turn != null && hudTurn < turn) continue
    handled[key] = true
    fresh = true
  }
  if (prev.level == null) return { memory: { level, handled }, open: false }
  if (!fresh) {
    // Nível mexido por fora de um turno (Diário, desfazer): só acompanha.
    return { memory: level === prev.level ? prev : { level, handled }, open: false }
  }
  return { memory: { level, handled }, open: level > prev.level }
}

function traitLock(trait, level, mine, blocked) {
  const minLevel = int(trait.min_level) || 1
  if (level < minLevel) return `pede nível ${minLevel}`
  const missing = (Array.isArray(trait.requires) ? trait.requires : []).filter((name) => !mine.has(fold(name)))
  if (missing.length > 0) return `pede antes: ${missing.join(', ')}`
  const excludes = (Array.isArray(trait.excludes) ? trait.excludes : []).map(fold)
  if (blocked.has(fold(trait.name)) || excludes.some((name) => mine.has(name))) return 'não combina com seus traços'
  return ''
}

// {nome do traço: motivo} dos traços que o personagem ainda não pode escolher.
export function traitLocks(view) {
  const data = view?.traits && typeof view.traits === 'object' ? view.traits : {}
  const catalog = Array.isArray(data.catalog) ? data.catalog.filter((row) => row && row.name) : []
  const mine = new Set((Array.isArray(data.chosen) ? data.chosen : []).map(fold))
  const blocked = new Set(catalog.filter((row) => mine.has(fold(row.name)))
    .flatMap((row) => (Array.isArray(row.excludes) ? row.excludes : []).map(fold)))
  const level = int(view?.progress?.level) || 1
  const out = {}
  for (const row of catalog) {
    if (mine.has(fold(row.name))) continue
    const reason = traitLock(row, level, mine, blocked)
    if (reason) out[row.name] = reason
  }
  return out
}

// Tudo o que o cartão mostra, a partir de GET /sim. null sem personagem.
export function levelUpModel(view) {
  const progress = view?.progress
  const actor = view?.actor
  if (!progress || !actor || typeof actor !== 'object') return null
  const level = int(progress.level) || 1
  const points = {
    attribute: Math.max(0, int(progress.points?.attribute) || 0),
    trait: Math.max(0, int(progress.points?.trait) || 0),
  }
  const cap = int(progress.attribute_cap)
  const step = int(progress.attribute_step) || 1
  const abilities = actor.abilities && typeof actor.abilities === 'object' ? actor.abilities : {}
  const attributes = Object.keys(abilities).map((key) => {
    const value = int(abilities[key]) ?? 0
    const names = view.attribute_names?.[key]
    return {
      key,
      label: names?.short || ABILITY_LABEL[key] || key.toUpperCase(),
      name: names?.name || '',
      value,
      next: value + step,
      canRaise: points.attribute > 0 && (cap == null || value + step <= cap),
    }
  })

  const data = view.traits && typeof view.traits === 'object' ? view.traits : {}
  const catalog = Array.isArray(data.catalog) ? data.catalog.filter((row) => row && row.name) : []
  const mine = new Set((Array.isArray(data.chosen) ? data.chosen : []).map(fold))
  const blocked = new Set(catalog.filter((row) => mine.has(fold(row.name)))
    .flatMap((row) => (Array.isArray(row.excludes) ? row.excludes : []).map(fold)))
  const traitGroups = []
  for (const category of Array.isArray(data.categories) ? data.categories : []) {
    const rows = catalog.filter((row) => row.category === category.id)
    const taken = rows.filter((row) => mine.has(fold(row.name))).length
    const free = Math.max(0, (int(category.start) || 0) - taken)
    if (free === 0 && points.trait === 0) continue
    const options = rows.filter((row) => !mine.has(fold(row.name))).map((row) => ({
      name: row.name,
      description: row.description || '',
      powers: Array.isArray(row.powers) ? row.powers : [],
      items: (Array.isArray(row.items) ? row.items : []).map((item) => item?.name).filter(Boolean),
      locked: traitLock(row, level, mine, blocked),
    }))
    if (options.length === 0) continue
    traitGroups.push({ id: category.id, name: category.name || category.id, free, options })
  }

  const unlocked = (Array.isArray(progress.titles) ? progress.titles : []).filter((row) => typeof row === 'string' && row)
  const chosen = progress.title_chosen === true
  const titles = unlocked.length === 0 ? [] : [
    { value: '', label: 'Automático (o mais novo)', selected: !chosen },
    ...unlocked.map((title) => ({ value: title, label: title, selected: chosen && title === progress.title })),
  ]
  const canPickTrait = traitGroups.some((group) => group.options.some((row) => !row.locked))
  return {
    level,
    title: progress.title || '',
    xp: int(progress.xp) ?? 0,
    nextXp: int(progress.next_xp),
    points,
    attributes,
    canRaise: attributes.some((row) => row.canRaise),
    traitGroups,
    titles,
    // Ainda há o que gastar aqui? (ponto de traço sem opção aberta não conta)
    pending: (points.attribute > 0 && attributes.some((row) => row.canRaise)) || canPickTrait,
  }
}
