// Cartões de quem está na cena (estilo Voyage): barra de vida quando o motor
// sabe a vida. O jogador vem de hud.actor; grupo e inimigos, pelo nome.

import { vitalView } from '../vitalView.js'

function headName(name) {
  return String(name || '').split(',')[0].trim().toLowerCase()
}

function vitals(row, tone) {
  if (!row || typeof row !== 'object') return null
  const hp = Number(row.hp)
  const max = Number(row.hp_max)
  if (!Number.isFinite(hp) || !Number.isFinite(max) || max <= 0) return null
  const pct = Math.max(0, Math.min(1, hp / max))
  return { hp, max, pct, tone: tone === 'foe' ? 'foe' : pct <= 0.25 ? 'low' : 'good' }
}

export function cardVitals(card, hud, playerCardId = '') {
  if (!card || !hud || typeof hud !== 'object') return null
  if (playerCardId && card.id === playerCardId) return vitals(hud.actor, 'self')
  const wanted = headName(card.title)
  if (!wanted) return null
  const named = (rows) => (Array.isArray(rows) ? rows : []).find((row) => headName(row?.name) === wanted)
  return vitals(named(hud.party), 'party') || vitals(named(hud.foes), 'foe')
}

// Estado perto da morte ("Quase morto", "Morrendo (2)", "Caído") de quem o motor
// acompanha: você e o grupo. Inimigo não tem contagem. null quando está bem.
export function cardVitalState(card, hud, playerCardId = '') {
  if (!card || !hud || typeof hud !== 'object') return null
  if (playerCardId && card.id === playerCardId) return vitalView(hud.actor)
  const wanted = headName(card.title)
  if (!wanted) return null
  const row = (Array.isArray(hud.party) ? hud.party : []).find((item) => headName(item?.name) === wanted)
  return vitalView(row)
}

// Dano ou cura entre duas leituras da vida do mesmo cartão. null quando não
// há o que mostrar (primeira leitura, vida desconhecida ou sem mudança).
export function vitalsChange(before, after) {
  if (!before || !after) return null
  const from = Number(before.hp)
  const to = Number(after.hp)
  if (!Number.isFinite(from) || !Number.isFinite(to) || from === to) return null
  const amount = Math.abs(to - from)
  const kind = to < from ? 'damage' : 'heal'
  return { kind, amount, label: kind === 'damage' ? `-${amount}` : `+${amount}` }
}

// Frase para leitor de tela: "Raptor perdeu 3 de vida".
export function vitalsChangeText(name, change) {
  if (!change) return ''
  const who = String(name || '').split(',')[0].trim() || 'Personagem'
  return change.kind === 'damage'
    ? `${who} perdeu ${change.amount} de vida`
    : `${who} recuperou ${change.amount} de vida`
}
