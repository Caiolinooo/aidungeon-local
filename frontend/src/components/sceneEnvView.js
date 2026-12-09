// Hora, clima e sentimentos da cena em texto curto.
// Lê o payload da cena (environment, cast[].feeling) e sheet.feelings dos cards.
// O corte de nível é o mesmo de backend/app/npc_feelings.py.

const LEVELS = ['leve', 'moderado', 'forte']

// Número de verdade: rejeita null, '' e texto que não é número.
export function toNumber(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : NaN
  if (typeof value === 'string' && value.trim()) return Number(value)
  return NaN
}

function text(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function lower(value) {
  return text(value).toLocaleLowerCase('pt-BR')
}

export function feelingLevel(intensity) {
  const value = toNumber(intensity)
  if (Number.isNaN(value)) return ''
  if (value >= 70) return 'forte'
  if (value >= 35) return 'moderado'
  return 'leve'
}

// {hour: 20, weather_label: 'Chuva'} -> '20h · chuva'
export function environmentLabel(env) {
  if (!env || typeof env !== 'object') return ''
  const parts = []
  const hour = toNumber(env.hour)
  if (Number.isInteger(hour) && hour >= 0 && hour <= 23) parts.push(`${hour}h`)
  const weather = lower(env.weather_label)
  if (weather) parts.push(weather)
  return parts.join(' · ')
}

// view do backend {label, level, toward_name} -> 'ressentimento forte por você'
export function feelingText(feeling) {
  if (!feeling || typeof feeling !== 'object') return ''
  const label = lower(feeling.label)
  if (!label) return ''
  const level = LEVELS.includes(feeling.level) ? feeling.level : feelingLevel(feeling.intensity)
  const toward = text(feeling.toward_name)
  return [label, level].filter(Boolean).join(' ') + (toward ? ` por ${toward}` : '')
}

function towardName(toward, nameById) {
  if (typeof toward !== 'string' || !toward) return ''
  const name = text(nameById && typeof nameById === 'object' ? nameById[toward] : '')
  if (name) return name
  return toward === 'player' ? 'você' : ''
}

// Até 3 sentimentos da ficha, do mais forte para o mais fraco.
export function feelingsGlance(sheet, nameById = {}) {
  const raw = Array.isArray(sheet?.feelings) ? sheet.feelings : []
  return raw
    .filter((item) => item && typeof item === 'object' && text(item.label) && toNumber(item.intensity) > 0)
    .map((item) => ({ item, intensity: Math.min(100, toNumber(item.intensity)) }))
    .sort((a, b) => b.intensity - a.intensity)
    .slice(0, 3)
    .map(({ item, intensity }) => {
      const label = text(item.label)
      const level = feelingLevel(intensity)
      const name = towardName(item.toward, nameById)
      return { label, level, towardName: name, text: feelingText({ label, level, toward_name: name }) }
    })
}
