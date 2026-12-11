/** Refazer o último turno desfeito. Usa `request` de api.js. */

import { request } from '../api.js'

export const redoStatus = (id, { signal } = {}) => request(`/adventures/${id}/redo`, { signal })

export const redoTurn = (id) => request(`/adventures/${id}/redo`, { method: 'POST' })
