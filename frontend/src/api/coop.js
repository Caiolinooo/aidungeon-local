/** Mesa cooperativa (rodada simultânea, chat da mesa, convite). Contrato em
 * backend/app/routes/coop.py. A resolução (POST /coop/resolve) é um stream e
 * fica com o runStream do Play.jsx.
 */

import { request } from '../api.js'

const base = (id) => `/adventures/${id}/coop`

export const getCoop = (id) => request(base(id))

export const setCoop = (id, { enabled, absence_policy } = {}) =>
  request(base(id), { method: 'PATCH', body: { enabled, absence_policy } })

// Devolve { intent, coop }.
export const putIntent = (id, { type = 'do', text, client_id = '' }) =>
  request(`${base(id)}/intent`, { method: 'PUT', body: { type, text, client_id } })

export const withdrawIntent = (id) => request(`${base(id)}/intent`, { method: 'DELETE' })

export const markPlayer = (id, username, { status, reply = '' }) =>
  request(`${base(id)}/players/${encodeURIComponent(username)}`, {
    method: 'POST', body: { status, reply },
  })

export const putNote = (id, gm_note) =>
  request(`${base(id)}/note`, { method: 'PUT', body: { gm_note: gm_note || '' } })

// Devolve { messages: [...] }.
export const listChat = (id, after = 0) =>
  request(`${base(id)}/chat?after=${Math.max(0, Number(after) || 0)}`)

// Devolve { message }.
export const postChat = (id, { text, client_id = '' }) =>
  request(`${base(id)}/chat`, { method: 'POST', body: { text, client_id } })

// Devolve { code, expires_at }.
export const createInvite = (id) => request(`${base(id)}/invites`, { method: 'POST', body: {} })

export const revokeInvite = (id, code) =>
  request(`${base(id)}/invites/${encodeURIComponent(code)}`, { method: 'DELETE' })

// Devolve { adventure_id, joined, needs_character }.
export const joinByCode = (code) =>
  request('/coop/join', { method: 'POST', body: { code: String(code || '').trim() } })
