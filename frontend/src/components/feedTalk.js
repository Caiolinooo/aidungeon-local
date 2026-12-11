// Ações por trecho do feed: de quem é a fala (para abrir a conversa com o NPC
// pelo nome) e o menu "…" de cada resposta do narrador.
// Sem React, para os testes do node --test.
import { castCardAction } from './sceneTalk.js'

function fold(name) {
  return String(name || '')
    .split(',')[0]
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase()
}

export function shortName(title) {
  return String(title || '').split(',')[0].trim()
}

// Com quem dá para conversar em privado: NPCs vivos e presentes, nunca você
// nem o personagem de outro jogador (mesma regra do clique no retrato).
export function talkTargets(cards, playerCardId = '') {
  return (Array.isArray(cards) ? cards : []).filter((card) => (
    card && card.id && card.type === 'character' && castCardAction(card, playerCardId) === 'talk'
  ))
}

// Chave estável da lista (o feed só re-renderiza quando ela muda de verdade).
export function talkKey(targets) {
  return (Array.isArray(targets) ? targets : []).map((card) => `${card.id}:${card.title || ''}`).join('\u0000')
}

// Card de quem fala. Vale o nome antes da vírgula; "Tomás" acha "Tomás
// Ferreiro" quando só um card começa assim. Sem certeza, não há botão.
export function speakerCard(speaker, targets) {
  const wanted = fold(speaker)
  if (!wanted) return null
  const list = Array.isArray(targets) ? targets : []
  const exact = list.find((card) => fold(card.title) === wanted)
  if (exact) return exact
  const loose = list.filter((card) => {
    const name = fold(card.title)
    return name && (name.startsWith(`${wanted} `) || wanted.startsWith(`${name} `))
  })
  return loose.length === 1 ? loose[0] : null
}

// NPCs que falam neste trecho, na ordem, sem repetir.
export function turnTalkCards(blocks, targets) {
  const out = []
  for (const block of Array.isArray(blocks) ? blocks : []) {
    if (block?.kind !== 'dialogue' || !block.speaker) continue
    const card = speakerCard(block.speaker, targets)
    if (card && !out.some((item) => item.id === card.id)) out.push(card)
  }
  return out
}

// Itens do menu "…" de uma resposta do narrador.
export function turnMenuItems({ narrating = false, canEdit = true, talkCards = [] } = {}) {
  const items = [
    { id: 'copy', label: 'Copiar' },
    { id: 'listen', label: narrating ? 'Parar de ouvir' : 'Ouvir' },
    { id: 'edit', label: 'Editar', disabled: !canEdit },
  ]
  for (const card of Array.isArray(talkCards) ? talkCards : []) {
    items.push({ id: `talk:${card.id}`, label: `Conversar com ${shortName(card.title) || 'personagem'}`, card })
  }
  return items
}

// O menu "…" abre para cima quando não cabe embaixo e há mais espaço em cima.
// Cada item ocupa até 44 px no celular; 12 px de folga para a borda.
export function menuOpensUp({ top, bottom, boundsTop = 0, boundsBottom = 0, count = 0 } = {}) {
  if (!Number.isFinite(top) || !Number.isFinite(bottom)) return false
  const need = Math.max(0, Number(count) || 0) * 44 + 12
  const below = boundsBottom - bottom
  const above = top - boundsTop
  return below < need && above > below
}
