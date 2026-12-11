import { request } from '../api.js'

export function getWorldMap(adventureId) {
  return request(`/adventures/${adventureId}/map`)
}

export function travelTo(adventureId, cardId) {
  return request(`/adventures/${adventureId}/map/travel/${cardId}`, { method: 'POST', body: {} })
}

export function revealLocation(adventureId, cardId) {
  return request(`/adventures/${adventureId}/map/reveal/${cardId}`, { method: 'POST', body: {} })
}

// Saída na névoa: o cliente só conhece o id da rota, não o destino.
export function travelByLink(adventureId, linkId) {
  return request(`/adventures/${adventureId}/map/travel-link/${linkId}`, { method: 'POST', body: {} })
}

// Viagem como turno. Quem narra abre este caminho como stream (ver Play);
// jogador de mesa com mestre recebe 202 com a intenção enfileirada.
export const travelTurnPath = (adventureId) => `/adventures/${adventureId}/map/travel-turn`

export function requestTravelIntent(adventureId, body) {
  return request(travelTurnPath(adventureId), { method: 'POST', body })
}
