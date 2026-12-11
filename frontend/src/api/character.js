import { request } from '../api.js'

const base = (id) => `/adventures/${id}/sim`

export const spendAttribute = (id, name) =>
  request(`${base(id)}/actor/attribute`, { method: 'POST', body: { name } })

// Título entre os liberados; vazio volta ao automático.
export const chooseTitle = (id, title) =>
  request(`${base(id)}/actor/title`, { method: 'POST', body: { title } })

export const equipItem = (id, name) =>
  request(`${base(id)}/actor/equip`, { method: 'POST', body: { name } })

export const unequipItem = (id, name) =>
  request(`${base(id)}/actor/unequip`, { method: 'POST', body: { name } })

export const chooseTrait = (id, name) =>
  request(`${base(id)}/actor/traits`, { method: 'POST', body: { name } })

export const dropTrait = (id, name) =>
  request(`${base(id)}/actor/traits/${encodeURIComponent(name)}`, { method: 'DELETE' })

export const addCompanion = (id, cardId, band = 'normal') =>
  request(`${base(id)}/party`, { method: 'POST', body: { card_id: cardId, band } })

export const removeCompanion = (id, key) =>
  request(`${base(id)}/party/${encodeURIComponent(key)}`, { method: 'DELETE' })

export const setEnding = (id, body) =>
  request(`${base(id)}/ending`, { method: 'POST', body })

export const choosePremade = (id, name) =>
  request(`${base(id)}/actor/premade`, { method: 'POST', body: { name } })

export const forgetPower = (id, name) =>
  request(`${base(id)}/actor/powers/${encodeURIComponent(name)}`, { method: 'DELETE' })

export const setArea = (id, name) =>
  request(`/adventures/${id}/map/area`, { method: 'POST', body: { name } })

// Conquistas do jogador logado (todas as aventuras).
export const getAchievements = () => request('/users/me/achievements')
