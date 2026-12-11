/** Comunidade no servidor do operador: avisos, perfil, seguir, preferências
 * por conta, aviso de manutenção, mesas abertas e trecho por link.
 * Contratos em backend/app/routes/community.py, users.py e scene_share.py.
 */

import { getToken } from '../auth.js'
import { API_BASE, ApiError, request } from '../api.js'

const enc = encodeURIComponent

// ------------------------------------------------------------------ avisos
// { unread, items: [{ id, kind, payload, created_at, read_at }] }
export const listNotifications = (limit = 50) => request(`/notifications?limit=${limit}`)

// Sem ids marca todos. Devolve { marked, unread }.
export const markNotificationsRead = (ids) =>
  request('/notifications/read', { method: 'POST', body: ids ? { ids } : {} })

// ---------------------------------------------------------- perfil e seguir
export const getProfile = (name) => request(`/users/${enc(name)}/profile`)

export const setFollow = (name, on) =>
  request(`/users/${enc(name)}/follow`, { method: on ? 'PUT' : 'DELETE' })

// Outra frente pode criar esta rota; sem ela o perfil só não mostra conquistas.
export async function getMyAchievements() {
  try {
    const data = await request('/users/me/achievements')
    const list = Array.isArray(data) ? data : data?.achievements
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}

// ------------------------------------------------------------ preferências
export const getPrefs = () => request('/users/me/prefs')

export const putPrefs = (prefs) => request('/users/me/prefs', { method: 'PUT', body: { prefs } })

// --------------------------------------------------------------- manutenção
// Público: a tela de login também lê. Falha de rede vira "sem aviso".
export async function getMaintenance() {
  try {
    const res = await fetch(`${API_BASE}/api/maintenance`)
    if (!res.ok) return { active: false }
    return await res.json()
  } catch {
    return { active: false }
  }
}

export const postMaintenance = (minutes, message = '') =>
  request('/admin/maintenance', { method: 'POST', body: { minutes, message } })

export const clearMaintenance = () => request('/admin/maintenance', { method: 'DELETE' })

// ------------------------------------------------------------- mesas abertas
// { tables: [...], orientation: [...] }
export const listOpenTables = () => request('/coop/open')

export const getOpenTable = (adventureId) => request(`/coop/open/${enc(adventureId)}`)

export const setOpenTable = (adventureId, { open, note }) =>
  request(`/coop/open/${enc(adventureId)}`, { method: 'PUT', body: { open, note } })

// `heroId`: entra já com um dos heróis salvos de quem entra (opcional).
export const joinOpenTable = (adventureId, heroId = '') =>
  request(`/coop/open/${enc(adventureId)}/join`, { method: 'POST', body: heroId ? { hero_id: heroId } : {} })

// ----------------------------------------------------------- trecho por link
const shares = (adventureId) => `/adventures/${enc(adventureId)}/scene-shares`

// { shares, first_seq, last_seq, max_turns, is_owner, players, can_share, can_public }
export const listSceneShares = (adventureId) => request(shares(adventureId))

// Regra da mesa (só o dono): 'off' | 'accounts' | 'public'.
export const setSceneSharePlayers = (adventureId, players) =>
  request(`${shares(adventureId)}/players`, { method: 'PUT', body: { players } })

export const previewSceneShare = (adventureId, from_seq, to_seq) =>
  request(`${shares(adventureId)}/preview`, { method: 'POST', body: { from_seq, to_seq } })

export const createSceneShare = (adventureId, { from_seq, to_seq, title = '', public: open = false }) =>
  request(shares(adventureId), { method: 'POST', body: { from_seq, to_seq, title, public: open } })

export const patchSceneShare = (adventureId, token, changes) =>
  request(`${shares(adventureId)}/${enc(token)}`, { method: 'PATCH', body: changes })

export const revokeSceneShare = (adventureId, token) =>
  request(`${shares(adventureId)}/${enc(token)}`, { method: 'DELETE' })

// Leitura do link. Não usa `request`: um 401 aqui não derruba a sessão nem
// manda para o login — a página decide o que mostrar a quem não entrou.
function linkHeaders() {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export async function readSharedScene(token) {
  let res
  try {
    res = await fetch(`${API_BASE}/api/shared-scenes/${enc(token)}`, { headers: linkHeaders() })
  } catch {
    throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
  }
  if (!res.ok) {
    throw new ApiError(res.status, res.status === 401 ? 'unauthorized' : 'not_found',
      res.status === 401 ? 'Entre com a sua conta para ver este trecho.'
        : 'Este trecho não existe mais ou o link foi revogado.')
  }
  return res.json()
}

// Imagem do trecho como object URL (serve ao <img> e ao canvas do download).
export async function fetchSharedSceneImage(token, imageId) {
  const res = await fetch(
    `${API_BASE}/api/shared-scenes/${enc(token)}/images/${enc(imageId)}`,
    { headers: linkHeaders() },
  )
  if (!res.ok) throw new ApiError(res.status, 'not_found', 'Imagem indisponível.')
  return URL.createObjectURL(await res.blob())
}
