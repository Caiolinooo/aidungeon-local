/** Heróis salvos da conta ("passaporte"). Usa `request` de api.js. */

import { API_BASE, ApiError, notifyUnauthorized, request } from '../api.js'
import { getToken } from '../auth.js'

export const listHeroes = () => request('/heroes').then((data) => data?.heroes || [])

export const saveHero = ({ adventureId, withProgress = false, heroId } = {}) =>
  request('/heroes', {
    method: 'POST',
    body: { adventure_id: adventureId, with_progress: Boolean(withProgress), ...(heroId ? { hero_id: heroId } : {}) },
  })

export const updateHero = (id, changes) => request(`/heroes/${id}`, { method: 'PATCH', body: changes })

export const deleteHero = (id) => request(`/heroes/${id}`, { method: 'DELETE' })

/** Entra numa aventura já criada com um herói salvo. */
export const joinWithHero = (adventureId, heroId) =>
  request(`/adventures/${adventureId}/character/from-hero`, { method: 'POST', body: { hero_id: heroId } })

// <img> não manda o Bearer: o retrato vem por fetch autenticado e vira blob URL.
export async function fetchHeroPortrait(id) {
  const token = getToken()
  let res
  try {
    res = await fetch(`${API_BASE}/api/heroes/${id}/portrait`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
  } catch {
    throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
  }
  if (!res.ok) {
    if (res.status === 401) notifyUnauthorized()
    throw new ApiError(res.status, 'http_error', 'Retrato indisponível.')
  }
  return res.blob()
}
