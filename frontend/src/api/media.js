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
