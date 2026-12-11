/** Tela inicial: lixeira, mundos originais, busca global e atividade. Usa `request` de api.js. */

import { request } from '../api.js'

export const listTrash = () => request('/adventures?trash=1')

export const restoreAdventure = (id) => request(`/adventures/${id}/restore`, { method: 'POST' })

/** Apaga de vez uma aventura que já está na lixeira. */
export const purgeAdventure = (id) => request(`/adventures/${id}?purge=1`, { method: 'DELETE' })

export const starterWorlds = () => request('/starter-worlds').then((data) => data?.worlds || [])

export const searchAll = (q, { signal } = {}) =>
  request(`/search?q=${encodeURIComponent(q)}`, { signal })

export const myStats = () => request('/users/me/stats')
