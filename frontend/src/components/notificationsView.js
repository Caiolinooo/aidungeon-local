// Avisos do sino e do banner de manutenção: texto e destino de cada um.

import { profilePath, publicationPath } from './catalog/catalogView.js'

export function notificationView(item = {}) {
  const p = item.payload && typeof item.payload === 'object' ? item.payload : {}
  const title = p.title ? `«${p.title}»` : 'um mundo'
  const by = p.by || 'Alguém'
  switch (item.kind) {
    case 'new_version':
      return {
        text: `${title} ganhou a versão ${p.version || 'nova'}.`,
        to: p.publication_id ? publicationPath(p.publication_id) : '/catalog',
      }
    case 'feedback_reply':
      return {
        text: `${by} respondeu à sua avaliação de ${title}.`,
        to: p.publication_id ? `${publicationPath(p.publication_id)}&tab=avaliacoes` : '/catalog',
      }
    case 'remix':
      return {
        text: `${by} fez um remix de ${title}.`,
        to: p.publication_id ? publicationPath(p.publication_id) : '/catalog',
      }
    case 'follow':
      return { text: `${by} começou a seguir você.`, to: p.by ? profilePath(p.by) : '/catalog' }
    case 'scene_share':
      // Para o dono da mesa: um jogador criou um link de cena (dá para revogar
      // em Mais ações → Compartilhar cena).
      return {
        text: `${by} compartilhou uma cena de ${p.title ? `«${p.title}»` : 'uma mesa sua'}.`,
        to: p.adventure_id ? `/play/${encodeURIComponent(p.adventure_id)}` : '/',
      }
    default:
      return { text: 'Novidade no servidor.', to: '/catalog' }
  }
}

export function badgeText(unread) {
  const n = Number(unread) || 0
  if (n <= 0) return ''
  return n > 9 ? '9+' : String(n)
}

// Minutos que faltam pelo horário do aviso (o relógio do aparelho segue
// andando entre uma leitura e outra do servidor).
export function minutesLeft(state, now = Date.now()) {
  if (!state?.active) return 0
  const until = new Date(state.until).getTime()
  if (Number.isNaN(until)) return Math.max(0, Number(state.minutes) || 0)
  return Math.max(0, Math.ceil((until - Number(now)) / 60000))
}

export function maintenanceText(state, now = Date.now()) {
  const minutes = minutesLeft(state, now)
  if (!state?.active || minutes <= 0) return ''
  const message = String(state.message || '').trim()
  return `${message ? `${message.replace(/[.\s]+$/, '')}. ` : 'Manutenção no servidor. '}Voltamos em ~${minutes} min.`
}

// Evento `maintenance` do canal da partida (string JSON ou objeto).
export function parseMaintenanceEvent(data) {
  try {
    const value = typeof data === 'string' ? JSON.parse(data) : data
    return value && typeof value === 'object' ? value : { active: false }
  } catch {
    return { active: false }
  }
}
