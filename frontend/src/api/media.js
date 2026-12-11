/** Mídia: versões da arte de cena, galeria, arte de item, mídia de mundo e
 * trilha no servidor. Usa `request` de api.js — não editar api.js.
 */

import { API_BASE, ApiError, notifyUnauthorized, request } from '../api.js'
import { getToken } from '../auth.js'

function query(params) {
  const p = new URLSearchParams()
  for (const [key, value] of Object.entries(params || {})) {
    if (value != null && value !== '' && value !== false) p.set(key, String(value))
  }
  const text = p.toString()
  return text ? `?${text}` : ''
}

// Arquivo autenticado (<img>, <audio> e âncoras não levam o header Bearer).
export async function fetchBlob(path) {
  const token = getToken()
  let res
  try {
    res = await fetch(`${API_BASE}/api${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
  } catch {
    throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
  }
  if (!res.ok) {
    if (res.status === 401) notifyUnauthorized()
    throw new ApiError(res.status, 'http_error', `Não foi possível abrir o arquivo (${res.status}).`)
  }
  return res.blob()
}

// --------------------------------------------------- versões da arte de cena
export function getSceneArt(adventureId, signature) {
  return request(`/adventures/${adventureId}/scene-art/${signature}`)
}

export function generateSceneArt(adventureId, signature) {
  return request(`/adventures/${adventureId}/scene-art/${signature}/generate`, { method: 'POST', body: {} })
}

export function chooseSceneArt(adventureId, signature, imageId) {
  return request(`/adventures/${adventureId}/scene-art/${signature}/current`, {
    method: 'PUT', body: { image_id: imageId },
  })
}

export function restoreSceneArt(adventureId, signature) {
  return request(`/adventures/${adventureId}/scene-art/${signature}/restore`, { method: 'POST', body: {} })
}

export { query as mediaQuery }

// ------------------------------------------------------------------ galeria
// GET /api/images?mine=1 — só aventuras que a pessoa possui ou divide.
export function listMyImages(filters = {}) {
  const { adventureId, kind, q, favorite, collection, limit, offset } = filters
  return request(`/images${query({
    mine: 1, adventure_id: adventureId, kind, q, favorite: favorite ? 1 : '', collection, limit, offset,
  })}`)
}

export function markImage(imageId, { collection = '', on = true } = {}) {
  return request(`/gallery/images/${imageId}/mark`, { method: 'PUT', body: { collection, on } })
}

export function renameCollection(name, newName) {
  return request('/gallery/collections', { method: 'PATCH', body: { name, new_name: newName } })
}

export function deleteCollection(name) {
  return request(`/gallery/collections/${encodeURIComponent(name)}`, { method: 'DELETE' })
}

export function deleteImage(imageId) {
  return request(`/images/${imageId}`, { method: 'DELETE' })
}

export function getPortraitProgress(adventureId) {
  return request(`/gallery/adventures/${adventureId}/portraits`)
}

export function queueMissingPortraits(adventureId) {
  return request(`/gallery/adventures/${adventureId}/portraits`, { method: 'POST', body: {} })
}

export function fetchImageFile(imageId) {
  return fetchBlob(`/images/${imageId}`)
}

// ------------------------------------------------ reusar imagem / arte de item
function form(fields) {
  const body = new FormData()
  for (const [key, value] of Object.entries(fields)) {
    if (value != null && value !== '') body.append(key, value)
  }
  return body
}

// Capa de publicação ou de mundo a partir da galeria. Devolve { cover_image }.
export function createCover(imageId) {
  return request('/media/covers', { method: 'POST', body: { image_id: imageId } })
}

// Retrato (personagem) ou ilustração (local) de um card da aventura.
export function setCardArt(adventureId, cardId, imageId) {
  return request(`/adventures/${adventureId}/cards/${cardId}/art`, { method: 'PUT', body: { image_id: imageId } })
}

// Ilustração de um lugar do mapa, pelo dono. mode: 'upload' (file) | 'image_id' (imageId).
export function setLocationIllustration(adventureId, cardId, { mode, imageId, file } = {}) {
  return request(`/adventures/${adventureId}/map/locations/${cardId}/illustration`, {
    method: 'POST', body: form({ mode, image_id: imageId, file }),
  })
}

// mode: 'generate' | 'upload' (file) | 'image_id' (imageId).
export function setItemImage(adventureId, name, { mode, imageId, file } = {}) {
  return request(`/adventures/${adventureId}/sim/items/${encodeURIComponent(name)}/image`, {
    method: 'POST', body: form({ mode, image_id: imageId, file }),
  })
}

// ------------------------------------------------ mídia de mundo (cenário)
export function requestCardMedia(scenarioId, { mode, title, cardType, entry, prompt, imageId, file } = {}) {
  return request(`/scenarios/${scenarioId}/media/cards`, {
    method: 'POST',
    body: form({ mode, title, card_type: cardType, entry, prompt, image_id: imageId, file }),
  })
}

export function listScenarioMediaJobs(scenarioId) {
  return request(`/scenarios/${scenarioId}/media/jobs`)
}

export function cancelScenarioMediaJob(scenarioId, jobId) {
  return request(`/scenarios/${scenarioId}/media/jobs/${jobId}`, { method: 'DELETE' })
}

export function fetchMediaImage(imageId) {
  return fetchBlob(`/media/images/${imageId}`)
}
