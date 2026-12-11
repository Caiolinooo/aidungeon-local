/** Retrato próprio do personagem e o histórico de retratos. Usa `request` de api.js. */

import { request } from '../api.js'

export function uploadPortrait(adventureId, cardId, file) {
  const form = new FormData()
  form.append('file', file)
  return request(`/adventures/${adventureId}/cards/${cardId}/portrait`, { method: 'PUT', body: form })
}

export const portraitHistory = (adventureId, cardId) =>
  request(`/adventures/${adventureId}/cards/${cardId}/portrait/history`)

/** Sem imageId volta ao retrato imediatamente anterior. */
export const revertPortrait = (adventureId, cardId, imageId) =>
  request(`/adventures/${adventureId}/cards/${cardId}/portrait/revert`, {
    method: 'POST', body: imageId ? { image_id: imageId } : {},
  })
