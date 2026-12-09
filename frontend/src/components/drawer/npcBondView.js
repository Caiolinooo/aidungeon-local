// Leitura compacta da ficha para a aba NPCs.
// stance segue os limiares de backend/app/npc_bonds.py quando a ficha ainda não gravou posture.

import { desireText } from '../lifeView.js'

const ALIGNMENTS = ['aliado', 'neutro', 'desconfiado', 'oposto']
const STANCES = ['help', 'resist', 'flirt', 'flee', 'attack', 'negotiate', 'avoid']

export const STANCE_LABEL = {
  help: 'ajuda',
  resist: 'recua',
  flirt: 'se aproxima',
  flee: 'foge',
  attack: 'parte pra cima',
  negotiate: 'negocia',
  avoid: 'evita',
}

export const ALIGNMENT_LABEL = {
  aliado: 'aliado',
  neutro: 'neutro',
  desconfiado: 'desconfiado',
  oposto: 'oposto',
}

const BOND_DEFAULTS = {
  relationship: 40,
  trust: 40,
  distrust: 30,
  fear: 15,
  desire: 15,
  boldness: 40,
}

function clamp(value, fallback) {
  const number = Number.parseInt(value, 10)
  if (!Number.isFinite(number)) return fallback
  return Math.max(0, Math.min(100, number))
}

export function readBonds(sheet) {
  const raw = sheet?.bonds && typeof sheet.bonds === 'object' ? sheet.bonds : {}
  const bonds = {}
  for (const key of Object.keys(BOND_DEFAULTS)) {
    bonds[key] = clamp(raw[key], BOND_DEFAULTS[key])
  }
  return bonds
}

export function stanceOf(bonds, obedience = '') {
  if (obedience === 'obedient_compelled') return 'help'
  const trust = bonds.trust
  const fear = bonds.fear
  const desire = bonds.desire
  const boldness = bonds.boldness
  const relationship = bonds.relationship
  if (fear >= 70 && boldness < 55) return 'flee'
  if (fear >= 60 && trust <= 25) return 'flee'
  if (trust <= 25 && boldness >= 60 && relationship <= 35) return 'attack'
  if (bonds.distrust >= 60) return 'resist'
  if (desire >= 65 && trust >= 35 && fear < 50) return 'flirt'
  if (trust >= 55 && relationship >= 50 && fear < 45) return 'help'
  return 'resist'
}

export function relationStage(bonds, alignment) {
  if (alignment === 'oposto' || bonds.distrust >= 70) return 'rompimento'
  if (alignment === 'desconfiado' || bonds.distrust >= 50) return 'cautela'
  if (alignment === 'aliado' && bonds.trust >= 70 && bonds.relationship >= 70) return 'aliança'
  if (alignment === 'aliado') return 'aproximação'
  return 'distância'
}

function clean(value, limit = 160) {
  const text = String(value ?? '').replace(/\s+/g, ' ').trim()
  if (!text || /\[Adjudicação|motivação oculta|\bcue\b/i.test(text)) return ''
  return text.slice(0, limit)
}

function visibleHistory(text) {
  const cleaned = clean(text, 240)
  const parts = cleaned.split(' | ')
  if (parts.length >= 3 && /^seq\s+\d+$/i.test(parts[0])) {
    return parts.slice(2).join(' | ')
  }
  return cleaned
}

function lastReason(relation) {
  if (!relation || typeof relation !== 'object') return ''
  const direct = clean(relation.reason || relation.last_reason)
  if (direct) return direct
  const history = Array.isArray(relation.history) ? relation.history : []
  for (let i = history.length - 1; i >= 0; i -= 1) {
    const item = history[i]
    if (typeof item === 'string') {
      const text = visibleHistory(item)
      if (text) return text
    } else if (item && typeof item === 'object') {
      const text = clean(item.reason || item.evidence || item.text)
      if (text) return text
    }
  }
  return ''
}

export function bondLogEntries(sheet, nameById = {}) {
  const raw = Array.isArray(sheet?.bond_log) ? sheet.bond_log : []
  const out = []
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const reason = clean(item.reason)
    const evidence = clean(item.evidence)
    const delta = item.delta && typeof item.delta === 'object' ? item.delta : {}
    if (!reason && !evidence) continue
    out.push({
      seq: item.seq ?? null,
      target: clean(item.target, 40) || 'player',
      target_name: clean(item.target_name, 80) || nameById?.[item.target] || '',
      delta,
      reason,
      evidence: evidence && evidence !== reason ? evidence : '',
    })
  }
  return out.slice(-4).reverse()
}

export function npcRelations(sheet, nameById) {
  const raw = sheet?.relations && typeof sheet.relations === 'object' ? sheet.relations : {}
  const out = []
  for (const [id, relation] of Object.entries(raw)) {
    if (!relation || typeof relation !== 'object' || Array.isArray(relation)) continue
    const reason = lastReason(relation)
    const trust = Number.isFinite(Number(relation.trust)) ? Number(relation.trust) : null
    const fear = Number.isFinite(Number(relation.fear)) ? Number(relation.fear) : null
    const affinity = Number.isFinite(Number(relation.affinity)) ? Number(relation.affinity) : null
    if (trust == null && fear == null && affinity == null && !reason) continue
    out.push({
      id,
      name: nameById?.[id] || 'NPC',
      trust,
      fear,
      affinity,
      reason,
    })
  }
  return out.slice(0, 4)
}

export function bondGlance(sheet, nameById) {
  const bonds = readBonds(sheet)
  const alignment = ALIGNMENTS.includes(sheet?.alignment) ? sheet.alignment : 'neutro'
  const storedStance = STANCES.includes(sheet?.stance) ? sheet.stance : ''
  const stage = clean(sheet?.stage, 40) || relationStage(bonds, alignment)
  const visual = sheet?.visual_state && typeof sheet.visual_state === 'object' ? sheet.visual_state : {}
  return {
    alignment,
    alignmentLabel: ALIGNMENT_LABEL[alignment],
    stage,
    stance: storedStance || stanceOf(bonds),
    bonds,
    log: bondLogEntries(sheet, nameById),
    relations: npcRelations(sheet, nameById),
    emotion: clean(visual.emotion, 40),
    pose: clean(visual.pose, 40),
  }
}

// Atividade da simulação (life.npcs[].activity) no gerúndio, para "Agora: …".
const ACTIVITY_LABEL = {
  eat: 'comendo',
  drink: 'bebendo',
  feed: 'se alimentando',
  sleep: 'dormindo',
  rest: 'descansando',
  wash: 'se lavando',
  social: 'conversando',
  fun: 'se divertindo',
  work: 'trabalhando',
  bladder: 'no banheiro',
  travel: 'viajando',
  other: '',
}

export function activityText(activity) {
  const raw = clean(activity, 60)
  if (!raw) return ''
  if (Object.prototype.hasOwnProperty.call(ACTIVITY_LABEL, raw)) return ACTIVITY_LABEL[raw]
  return /^[a-z]+(_[a-z]+)+$/.test(raw) ? raw.replace(/_/g, ' ') : raw
}

// Natureza da ficha (life_profile.nature) em frase curta, no molde de
// backend/app/sim/nature.describe. "" quando é tudo comum.
const NATURE_NEEDS = ['fome', 'sede', 'energia', 'higiene', 'social', 'diversao', 'bexiga']
const NEED_NONE = { fome: 'não come', sede: 'não bebe', energia: 'não dorme' }
const NEED_NAME = {
  fome: 'comida', sede: 'água', energia: 'sono', higiene: 'higiene',
  social: 'companhia', diversao: 'diversão', bexiga: 'bexiga',
}
const NAMED_SOURCE = /^(item|efeito|poder): (.+)$/

function needRule(rule) {
  if (rule === 'none') return 'none'
  const source = rule && typeof rule === 'object' ? clean(rule.replaced_by, 40) : ''
  return source ? { source } : 'normal'
}

export function natureText(nature) {
  if (typeof nature === 'string') return clean(nature, 160)
  if (!nature || typeof nature !== 'object' || Array.isArray(nature)) return ''
  const rawNeeds = nature.needs && typeof nature.needs === 'object' ? nature.needs : {}
  const rules = Object.fromEntries(NATURE_NEEDS.map((key) => [key, needRule(rawNeeds[key])]))
  const body = []
  if (NATURE_NEEDS.every((key) => rules[key] === 'none')) {
    body.push('sem necessidades')
  } else {
    const fed = NATURE_NEEDS.filter((key) => typeof rules[key] === 'object')
    if (!fed.includes('fome') && !fed.includes('sede')) {
      for (const key of Object.keys(NEED_NONE)) if (rules[key] === 'none') body.push(NEED_NONE[key])
    } else if (rules.energia === 'none') {
      body.push(NEED_NONE.energia)
    }
    for (const key of fed) {
      const source = rules[key].source
      const line = key === 'fome' || key === 'sede' ? `só ${source}`
        : key === 'energia' ? `usa ${source}` : `${source} no lugar de ${NEED_NAME[key]}`
      if (!body.includes(line)) body.push(line)
    }
  }
  const label = clean(nature.label, 40)
  const parts = body.length ? [body.join(', ')] : []
  if (nature.death === 'immortal') {
    const sources = Array.isArray(nature.sources) ? nature.sources.map((item) => clean(item, 80)) : []
    const named = sources.map((item) => NAMED_SOURCE.exec(item)?.[2] || '').find(Boolean) || ''
    parts.push(named && named.toLowerCase() !== label.toLowerCase() ? `imortal (${named})` : 'imortal')
  }
  const revive = nature.revive && typeof nature.revive === 'object' ? nature.revive : null
  const reviveSource = clean(revive?.source, 60)
  if (reviveSource) {
    const uses = Number.parseInt(revive.uses, 10)
    parts.push(`volta com ${reviveSource}${uses > 1 ? ` (${uses} vezes)` : ''}`)
  }
  const weaknesses = (Array.isArray(nature.weaknesses) ? nature.weaknesses : [])
    .map((item) => clean(item, 40)).filter(Boolean)
  if (weaknesses.length) parts.push(`${weaknesses.length > 1 ? 'fraquezas' : 'fraqueza'}: ${weaknesses.join(', ')}`)
  const shown = parts.filter((part) => part.toLowerCase() !== label.toLowerCase())
  if (!parts.length) return ''
  if (label) return shown.length ? `${label}: ${shown.join('; ')}` : label
  const line = shown.join('; ')
  return line.charAt(0).toUpperCase() + line.slice(1)
}

function desireLines(list) {
  return list
    .map((desire) => {
      const textLine = desireText(desire)
      const progress = Number(desire?.progress)
      return textLine
        ? { text: textLine, progress: Number.isFinite(progress) ? Math.max(0, Math.min(100, Math.round(progress))) : null }
        : null
    })
    .filter(Boolean)
    .slice(0, 3)
}

// Vida do NPC na aba NPCs: "Agora: …" (life.npcs do /sim), até 3 desejos e a
// natureza. Sem a view do /sim, os desejos vêm de sheet.life_profile.
export function lifeGlance(lifeNpc, sheet) {
  const npc = lifeNpc && typeof lifeNpc === 'object' ? lifeNpc : {}
  const profile = sheet?.life_profile && typeof sheet.life_profile === 'object' ? sheet.life_profile : {}
  // Backend novo: place é id de card e o nome vem em place_name.
  const place = clean('place_name' in npc ? npc.place_name : npc.place, 60)
  const doing = activityText(npc.activity)
  const now = doing && place ? `${doing} em ${place}` : doing || (place ? `em ${place}` : '')
  let desires = []
  if (Array.isArray(npc.desires) && npc.desires.length) {
    desires = desireLines(npc.desires)
  } else if (Array.isArray(profile.desires)) {
    const ranked = profile.desires
      .filter((desire) => desire && typeof desire === 'object')
      .map((desire) => ({ desire, weight: Number(desire.intensity) || 0 }))
      .sort((a, b) => b.weight - a.weight)
      .map(({ desire }) => desire)
    desires = desireLines(ranked)
  }
  return { now, desires, nature: natureText(profile.nature) }
}
