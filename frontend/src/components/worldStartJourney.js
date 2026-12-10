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

function modeOptions(summary) {
  return Array.isArray(summary?.mode_options) ? summary.mode_options.filter((m) => m && m.id) : []
}

function presets(summary) {
  return Array.isArray(summary?.premade) ? summary.premade.filter((p) => p && p.name) : []
}

/** Inícios que o jogador pode escolher; o primeiro é o padrão do mundo. */
export function journeyStarts(source) {
  return storyStartsFromScenario(source)
}

/**
 * Etapas com escolha real. Etapa vazia some: mundo sem modos pula Modo, um
 * único começo pula Começo, sem personagens prontos nem criação livre pula
 * Personagem. "Pronto" sempre fica — começar é sempre um clique explícito.
 */
export function journeySteps(source) {
  const summary = source?.world_summary || null
  const steps = []
  if (modeOptions(summary).length > 0) steps.push('mode')
  if (journeyStarts(source).length > 1) steps.push('start')
  if (summary && (presets(summary).length > 0 || summary.custom_allowed !== false)) steps.push('character')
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
  if (!wanted) return ''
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
  if (summary && summary.custom_allowed === false) return out
  const name = String(hero.character_name || '').trim()
  if (name) {
    out.character_name = name
    if (String(hero.character_background || '').trim()) out.character_background = hero.character_background
  }
  return out
}

/**
 * Corpo de POST /api/adventures. Mundo nativo manda scenario_id; publicação
 * manda publication_id + publication_version (o snapshot publicado, mesmo que o
 * cenário original já tenha sido apagado). Nunca os dois.
 */
export function adventurePayload({ kind, source, id, version, hero, startId }) {
  const summary = source?.world_summary || null
  const body = kind === 'publication'
    ? { publication_id: id, ...heroPayload(summary, hero), publication_version: version }
    : { scenario_id: id, ...heroPayload(summary, hero) }
  const start = startIdForPayload(source, startId)
  if (start) body.start_id = start
  return body
}

/** Linhas do resumo final, na ordem das etapas. */
export function journeySummary(source, { hero = {}, startId = '' } = {}) {
  const summary = source?.world_summary || null
  const rows = []
  const modes = modeOptions(summary)
  if (modes.length) {
    rows.push({ step: 'mode', label: STEP_LABELS.mode, value: modes.find((m) => m.id === hero.initial_mode)?.name || 'Sugerido pelo autor' })
  }
  const starts = journeyStarts(source)
  if (starts.length) {
    const chosen = starts.find((s) => s.id === startId) || starts[0]
    rows.push({ step: 'start', label: STEP_LABELS.start, value: chosen.title })
  }
  if (summary) {
    const clean = heroPayload(summary, hero)
    let value = clean.premade_name || clean.character_name || ''
    if (!value) value = summary.custom_allowed === false ? 'Escolher durante a aventura' : 'Criar durante a aventura'
    rows.push({ step: 'character', label: STEP_LABELS.character, value })
  }
  return rows
}
