// Lógica pura do Diário (SimTab): botões de vida conforme a natureza do
// personagem e a linha de cada NPC em português.

import { activityText } from './npcBondView.js'

export const LIFE_BUTTONS = [
  { label: 'Esperar 1h', activity: 'other', minutes: 60 },
  { label: 'Dormir 8h', activity: 'sleep', minutes: 480 },
  { label: 'Comer', activity: 'eat', minutes: 30 },
  { label: 'Beber', activity: 'drink', minutes: 10 },
  { label: 'Banho', activity: 'wash', minutes: 20 },
  { label: 'Socializar 1h', activity: 'social', minutes: 60 },
]

const FEED_BUTTON = { label: 'Alimentar-se', activity: 'feed', minutes: 30 }
const NEED_OF = { eat: 'fome', drink: 'sede' }

function replaced(rule) {
  return Boolean(rule && typeof rule === 'object' && String(rule.replaced_by ?? '').trim())
}

// Natureza com sede ou fome trocada (sangue, almas) ganha "Alimentar-se" e perde
// Comer e Beber da necessidade trocada ou que ela não tem.
export function lifeButtons(nature) {
  const needs = nature && typeof nature === 'object' && nature.needs && typeof nature.needs === 'object'
    ? nature.needs
    : {}
  if (!replaced(needs.sede) && !replaced(needs.fome)) return LIFE_BUTTONS
  const out = []
  for (const button of LIFE_BUTTONS) {
    const need = NEED_OF[button.activity]
    if (need && (replaced(needs[need]) || needs[need] === 'none')) {
      if (!out.includes(FEED_BUTTON)) out.push(FEED_BUTTON)
      continue
    }
    out.push(button)
  }
  return out
}

function clean(value) {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : ''
}

// "Tomás: trabalhando (Forja) · às 13:00 comendo".
export function npcLifeLine(npc) {
  const row = npc && typeof npc === 'object' ? npc : {}
  // Backend novo: place é id de card; o nome vem em place_name.
  const place = clean('place_name' in row ? row.place_name : row.place)
  let line = `${clean(row.name) || 'NPC'}: ${activityText(row.activity) || '…'}`
  if (place) line += ` (${place})`
  const reason = clean(row.reason)
  if (reason) line += ` — ${reason}`
  const next = row.agenda_next && typeof row.agenda_next === 'object' ? row.agenda_next : null
  const clock = clean(next?.clock)
  if (clock) {
    const doing = activityText(next.activity)
    line += ` · às ${clock}${doing ? ` ${doing}` : ''}`
  }
  return line
}

// Conquistas na ficha: uma linha compacta de selos. `hint` é o texto do title.
export function achievementBadges(payload) {
  const rows = Array.isArray(payload?.achievements) ? payload.achievements : []
  return rows
    .filter((row) => row && typeof row.id === 'string' && typeof row.title === 'string' && row.title)
    .map((row) => {
      const value = Number(row.progress?.value)
      const target = Number(row.progress?.target)
      const counted = Number.isFinite(value) && Number.isFinite(target) && target > 1
      const unlocked = row.unlocked === true
      return {
        id: row.id,
        title: row.title,
        unlocked,
        progress: !unlocked && counted ? `${Math.max(0, value)}/${target}` : '',
        hint: [row.description || '', unlocked ? 'Conquistada.' : (counted ? `${Math.max(0, value)} de ${target}.` : 'Ainda não.')]
          .filter(Boolean).join(' '),
      }
    })
}
