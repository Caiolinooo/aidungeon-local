// Rótulos e leituras curtas do mundo vivo: corpo (hud.body), desejos,
// notícias (life.news) e relógio (hud.clock). Só lê os campos do contrato
// 2026-12-09-mundo-vivo-contratos; qualquer outra chave é ignorada.

import { toNumber } from './sceneEnvView.js'

export const NEED_LABEL = {
  fome: 'Fome',
  sede: 'Sede',
  energia: 'Energia',
  higiene: 'Higiene',
  social: 'Social',
  diversao: 'Diversão',
  bexiga: 'Bexiga',
}

// Mesmas chaves de npc_sim.DESIRE_KINDS.
export const DESIRE_LABEL = {
  riqueza: 'Riqueza',
  status: 'Status',
  amor: 'Amor',
  vinganca: 'Vingança',
  seguranca: 'Segurança',
  conhecimento: 'Conhecimento',
  fe: 'Fé',
  liberdade: 'Liberdade',
  proteger: 'Proteger',
  fama: 'Fama',
  pertencer: 'Pertencer',
  sangue: 'Sangue',
}

// Como o alvo entra na frase; os outros tipos usam "Fama (Tomás)".
const DESIRE_JOIN = {
  vinganca: ' contra ',
  amor: ' por ',
  proteger: ' ',
  sangue: ' de ',
  pertencer: ' junto a ',
}

// Estágio de survival.stage -> tom do chip, do mais grave para o mais leve.
const STAGE_TONE = { critico: 'danger', forte: 'warn', leve: 'muted' }
const STAGE_ORDER = Object.keys(STAGE_TONE)

const MAX_WARNINGS = 4
const MAX_NEWS = 8

function text(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function clampInt(value, min, max) {
  return Math.max(min, Math.min(max, Math.round(value)))
}

// hud.body -> {chips: [{need, label, tone}], warnings: [str], nature: str}
export function bodyGlance(body) {
  const src = body && typeof body === 'object' ? body : {}
  const chips = (Array.isArray(src.stages) ? src.stages : [])
    .filter((item) => item && typeof item === 'object' && text(item.need) && STAGE_TONE[item.stage])
    .map((item) => ({
      need: text(item.need),
      label: text(item.label) || NEED_LABEL[text(item.need)] || '',
      tone: STAGE_TONE[item.stage],
      rank: STAGE_ORDER.indexOf(item.stage),
    }))
    .filter((chip) => chip.label)
    .sort((a, b) => a.rank - b.rank)
    .map(({ need, label, tone }) => ({ need, label, tone }))
  const warnings = [...new Set((Array.isArray(src.warnings) ? src.warnings : []).map(text).filter(Boolean))]
  return { chips, warnings: warnings.slice(0, MAX_WARNINGS), nature: text(src.nature) }
}

// {kind: 'vinganca', target_name: 'Tomás', progress: 40} -> 'Vingança contra Tomás · 40%'
export function desireText(desire) {
  if (!desire || typeof desire !== 'object') return ''
  const kind = text(desire.kind)
  const label = DESIRE_LABEL[kind] || text(desire.label)
  if (!label) return ''
  const target = text(desire.target_name) || (desire.target === 'player' ? 'você' : '')
  let line = label
  if (target) line += kind in DESIRE_JOIN ? `${DESIRE_JOIN[kind]}${target}` : ` (${target})`
  const progress = toNumber(desire.progress)
  if (!Number.isNaN(progress)) line += ` · ${clampInt(progress, 0, 100)}%`
  return line
}

// life.news (news.known) -> até 8 itens, novos primeiro, na ordem recebida.
export function newsItems(news) {
  if (!Array.isArray(news)) return []
  const items = []
  news.forEach((raw, index) => {
    if (!raw || typeof raw !== 'object' || !text(raw.text)) return
    const day = toNumber(raw.day)
    const importance = toNumber(raw.importance)
    const id = typeof raw.id === 'string' || typeof raw.id === 'number' ? String(raw.id).trim() : ''
    items.push({
      id: id || `n${index}`,
      day: Number.isInteger(day) ? day : null,
      clock: text(raw.clock),
      text: text(raw.text),
      importance: Number.isNaN(importance) ? 1 : clampInt(importance, 1, 5),
      new: raw.new === true,
    })
  })
  return [...items.filter((n) => n.new), ...items.filter((n) => !n.new)].slice(0, MAX_NEWS)
}

// hud.clock -> 'Dia 3 · 20:15 · chuva'
export function clockLabel(clock) {
  if (!clock || typeof clock !== 'object') return ''
  const parts = []
  const day = toNumber(clock.day)
  if (Number.isInteger(day) && day >= 1) parts.push(`Dia ${day}`)
  const time = text(clock.clock)
  if (/^\d{1,2}:\d{2}$/.test(time)) parts.push(time)
  const weather = text(clock.weather_label).toLocaleLowerCase('pt-BR')
  if (weather) parts.push(weather)
  return parts.join(' · ')
}
