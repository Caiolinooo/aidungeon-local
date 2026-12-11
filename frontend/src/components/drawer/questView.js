// Lógica pura do painel de missões: grupos do diário, recompensa e exigências.

import { matchesQuery } from './listSearch.js'

const CLOSED = ['completed', 'failed']

function list(value) {
  return Array.isArray(value) ? value.filter((row) => row && typeof row === 'object') : []
}

// Ativas / Disponíveis / (só o dono) Planejadas e ocultas / Concluídas e falhadas,
// mais os objetivos pessoais: os do jogador e, para o dono, os dos outros.
export function questGroups(quests, query = '') {
  const out = { active: [], available: [], backstage: [], closed: [], goals: [], otherGoals: [] }
  for (const quest of list(quests)) {
    if (!matchesQuery(query, quest.title, quest.description, list(quest.stages).map((stage) => stage.title))) continue
    if (quest.personal) {
      if (quest.mine) out.goals.push(quest)
      else out.otherGoals.push(quest)
    } else if (quest.status === 'accepted') out.active.push(quest)
    else if (quest.status === 'available') out.available.push(quest)
    else if (CLOSED.includes(quest.status)) out.closed.push(quest)
    else out.backstage.push(quest)
  }
  // Objetivo aberto primeiro; o concluído desce.
  out.goals.sort((a, b) => Number(a.status === 'completed') - Number(b.status === 'completed'))
  return out
}

// "40 XP · 30 de ouro · Chave de bronze, Tocha ×2", ou "" sem recompensa.
export function rewardText(quest, currency = 'ouro') {
  const reward = quest?.reward && typeof quest.reward === 'object' ? quest.reward : {}
  const xp = Number(reward.xp ?? quest?.xp)
  const gold = Number(reward.gold)
  const bits = []
  if (Number.isFinite(xp) && xp > 0) bits.push(`${xp} XP`)
  if (Number.isFinite(gold) && gold > 0) bits.push(`${gold} de ${String(currency || 'ouro').toLowerCase()}`)
  const items = list(reward.items)
    .filter((row) => typeof row.name === 'string' && row.name.trim())
    .map((row) => (Number(row.qty) > 1 ? `${row.name.trim()} ×${Number(row.qty)}` : row.name.trim()))
  if (items.length > 0) bits.push(items.join(', '))
  return bits.join(' · ')
}

// "Depois de: A chave (feita), O sino". Missão exigida que o jogador ainda não
// pode ver chega sem título e vira "outra missão".
export function requiresText(quest) {
  const rows = list(quest?.requires)
  if (rows.length === 0) return ''
  const names = rows.map((row) => {
    const title = typeof row.title === 'string' && row.title.trim() ? row.title.trim() : 'outra missão'
    return row.done ? `${title} (feita)` : title
  })
  return `Depois de: ${names.join(', ')}`
}
