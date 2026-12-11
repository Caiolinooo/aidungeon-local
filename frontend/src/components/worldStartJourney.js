// Jornada de começar um mundo (Home e publicações): Modo → Começo → Personagem →
// Pronto. Só decide quais etapas aparecem e monta o corpo de POST /api/adventures;
// o backend continua sendo quem valida modo, início, personagem e permissões.

import { storyStartsFromScenario } from '../api/storyStarts.js'

export const STEP_LABELS = {
  mode: 'Modo',
  start: 'Começo da história',
  character: 'Personagem',
  ready: 'Pronto',
}

/** Escolha "Escrever minha abertura" na etapa Começo (não é id de início do mundo). */
export const CUSTOM_START = '__custom__'
export const CUSTOM_START_MAX = 8000

function modeOptions(summary) {
  return Array.isArray(summary?.mode_options) ? summary.mode_options.filter((m) => m && m.id) : []
}

function presets(summary) {
  return Array.isArray(summary?.premade) ? summary.premade.filter((p) => p && p.name) : []
}

/** Classes e traços que o mundo oferece na criação, com o kit inicial de cada um. */
export function startTraits(summary) {
  return Array.isArray(summary?.start_traits) ? summary.start_traits.filter((t) => t && t.name) : []
}

/** Mundo sem resumo (cenário simples) aceita personagem próprio, logo também herói salvo. */
export function customAllowed(summary) {
  return !summary || summary.custom_allowed !== false
}

/** Inícios que o jogador pode escolher; o primeiro é o padrão do mundo. */
export function journeyStarts(source) {
  return storyStartsFromScenario(source)
}

/** Texto da abertura do anfitrião como vai para o backend, ou '' se não foi escrita. */
export function customStartText(startId, customStart) {
  if (startId !== CUSTOM_START) return ''
  return String(customStart || '').trim().slice(0, CUSTOM_START_MAX)
}

/** "Kit: Remo, Corda ×2" de um traço inicial, ou '' sem itens. */
export function kitLabel(trait) {
  const items = Array.isArray(trait?.items) ? trait.items.filter((item) => item && item.name) : []
  if (!items.length) return ''
  return `Kit: ${items.map((item) => (Number(item.qty) > 1 ? `${item.name} ×${item.qty}` : item.name)).join(', ')}`
}

/**
 * Etapas com escolha real. Mundo sem modos pula Modo. Começo sempre aparece:
 * mesmo com um único início dá para escrever a própria abertura. Personagem
 * aparece quando o mundo traz prontos ou criação livre, ou quando a conta tem
 * heróis salvos e o mundo aceita personagem próprio. "Pronto" sempre fica —
 * começar é sempre um clique explícito.
 */
export function journeySteps(source, { heroes = [] } = {}) {
  const summary = source?.world_summary || null
  const steps = []
  if (modeOptions(summary).length > 0) steps.push('mode')
  steps.push('start')
  const worldChoice = summary && (presets(summary).length > 0 || summary.custom_allowed !== false)
  if (worldChoice || ((heroes || []).length > 0 && customAllowed(summary))) steps.push('character')
  steps.push('ready')
  return steps
}

/**
 * Só manda start_id quando ele existe em story_starts do próprio cenário ou
 * snapshot. O início implícito (só opening_text) ganha id aleatório no front e
 * o backend recusaria; sem id ele já usa o primeiro início.
 */
export function startIdForPayload(source, startId) {
  const wanted = String(startId || '').trim()
  if (!wanted || wanted === CUSTOM_START) return ''
  const raw = Array.isArray(source?.story_starts) ? source.story_starts : []
  return raw.some((item) => item && String(item.id || '') === wanted) ? wanted : ''
}

/** Campos de personagem/modo limpos de sobras de escolhas trocadas no caminho. */
export function heroPayload(summary, hero = {}) {
  const out = {}
  const modes = modeOptions(summary)
  if (hero.initial_mode && modes.some((m) => m.id === hero.initial_mode)) out.initial_mode = hero.initial_mode
  if (hero.premade_name && presets(summary).some((p) => p.name === hero.premade_name)) {
    out.premade_name = hero.premade_name
    return out
  }
  if (!customAllowed(summary)) return out
  if (hero.hero_id) {
    // Herói salvo: começa no nível 1, a não ser que o anfitrião marque levar nível e itens.
    out.hero_id = hero.hero_id
    if (hero.hero_carry) out.hero_carry = true
    return out
  }
  const name = String(hero.character_name || '').trim()
  if (name) {
    out.character_name = name
    if (String(hero.character_background || '').trim()) out.character_background = hero.character_background
  }
  if (hero.starting_trait && startTraits(summary).some((t) => t.name === hero.starting_trait)) {
    out.starting_trait = hero.starting_trait
  }
  return out
}

/**
 * Corpo de POST /api/adventures. Mundo nativo manda scenario_id; publicação
 * manda publication_id + publication_version (o snapshot publicado, mesmo que o
 * cenário original já tenha sido apagado). Nunca os dois. A abertura escrita
 * pelo anfitrião (custom_start) entra no lugar do início escolhido.
 */
export function adventurePayload({ kind, source, id, version, hero, startId, customStart }) {
  const summary = source?.world_summary || null
  const body = kind === 'publication'
    ? { publication_id: id, ...heroPayload(summary, hero), publication_version: version }
    : { scenario_id: id, ...heroPayload(summary, hero) }
  const own = customStartText(startId, customStart)
  if (own) {
    body.custom_start = own
    return body
  }
  const start = startIdForPayload(source, startId)
  if (start) body.start_id = start
  return body
}

/** Linhas do resumo final, na ordem das etapas. */
export function journeySummary(source, { hero = {}, startId = '', customStart = '', heroes = [] } = {}) {
  const summary = source?.world_summary || null
  const rows = []
  const modes = modeOptions(summary)
  if (modes.length) {
    rows.push({ step: 'mode', label: STEP_LABELS.mode, value: modes.find((m) => m.id === hero.initial_mode)?.name || 'Sugerido pelo autor' })
  }
  const starts = journeyStarts(source)
  if (customStartText(startId, customStart)) {
    rows.push({ step: 'start', label: STEP_LABELS.start, value: 'Abertura escrita por você' })
  } else if (starts.length) {
    const chosen = starts.find((s) => s.id === startId) || starts[0]
    rows.push({ step: 'start', label: STEP_LABELS.start, value: chosen.title })
  } else {
    rows.push({ step: 'start', label: STEP_LABELS.start, value: 'Sem abertura — você define a primeira cena' })
  }
  if (journeySteps(source, { heroes }).includes('character')) {
    const clean = heroPayload(summary, hero)
    let value = clean.premade_name || clean.character_name || ''
    if (clean.hero_id) {
      const saved = (heroes || []).find((h) => h.id === clean.hero_id)
      value = `${saved?.name || 'Herói salvo'} · ${clean.hero_carry ? 'com nível e itens' : 'nível 1'}`
    } else if (clean.starting_trait) {
      value = value ? `${value} · ${clean.starting_trait}` : clean.starting_trait
    }
    if (!value) value = customAllowed(summary) ? 'Criar durante a aventura' : 'Escolher durante a aventura'
    rows.push({ step: 'character', label: STEP_LABELS.character, value })
  }
  return rows
}
