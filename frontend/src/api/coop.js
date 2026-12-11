/** Mesa cooperativa (rodada simultânea, chat da mesa, convite). Contrato em
 * backend/app/routes/coop.py. A resolução (POST /coop/resolve) é um stream e
 * fica com o runStream do Play.jsx.
 */

import { request } from '../api.js'

const base = (id) => `/adventures/${id}/coop`

// `passive`: leitura com a aba oculta (aviso do navegador); não conta presença.
export const getCoop = (id, { passive = false } = {}) =>
  request(passive ? `${base(id)}?passive=true` : base(id))

// Só as chaves enviadas mudam: enabled, absence_policy, max_seats (2–8),
// round_timer_s e turn_timeout_s (0, 60, 120, 300), pvp e gm_timeout
// ('resolve' ou 'wait': o que o cronômetro faz quando zera numa mesa com mestre).
export const setCoop = (id, cfg = {}) =>
  request(base(id), { method: 'PATCH', body: cfg })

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

// Dono/mestre: pausa ou retoma o cronômetro da rodada aberta. Devolve a mesa.
export const pauseTimer = (id, paused) =>
  request(`${base(id)}/timer`, { method: 'PUT', body: { paused: Boolean(paused) } })

// Devolve { messages: [...], chat_rev }.
export const listChat = (id, after = 0, { passive = false } = {}) =>
  request(`${base(id)}/chat?after=${Math.max(0, Number(after) || 0)}${passive ? '&passive=true' : ''}`)

// Devolve { message }. `to_user` faz um sussurro; `reply_to` responde a uma mensagem.
export const postChat = (id, { text, client_id = '', to_user = '', reply_to = null }) =>
  request(`${base(id)}/chat`, {
    method: 'POST', body: { text, client_id, to_user, ...(reply_to ? { reply_to } : {}) },
  })

export const editChat = (id, messageId, text) =>
  request(`${base(id)}/chat/${messageId}`, { method: 'PATCH', body: { text } })

export const deleteChat = (id, messageId) =>
  request(`${base(id)}/chat/${messageId}`, { method: 'DELETE' })

// "Fulano está escrevendo…": o servidor aceita um aviso a cada 2 s por jogador.
export const sendTyping = (id) => request(`${base(id)}/typing`, { method: 'POST', body: {} })

// Dono: pula a vez de quem travou a mesa. Devolve { skipped, coop }.
export const skipTurn = (id) => request(`${base(id)}/turn/skip`, { method: 'POST', body: {} })

// Mestre fala como NPC. Devolve { action, coop } (action só fora da rodada).
export const speakAsNpc = (id, npc_id, text) =>
  request(`${base(id)}/npc-line`, { method: 'POST', body: { npc_id, text } })

export const removeNpcLine = (id, index) =>
  request(`${base(id)}/npc-line/${index}`, { method: 'DELETE' })

// Personagem morto: solta a ficha antiga para criar outra na mesma campanha.
export const retireCharacter = (id) =>
  request(`${base(id)}/character/retire`, { method: 'POST', body: {} })

// Devolve { code, expires_at }.
export const createInvite = (id) => request(`${base(id)}/invites`, { method: 'POST', body: {} })

export const revokeInvite = (id, code) =>
  request(`${base(id)}/invites/${encodeURIComponent(code)}`, { method: 'DELETE' })

// Antes de entrar: { title, owner, players, max_seats, full, joined,
// needs_character, heroes_allowed, hero_carry }.
export const previewInvite = (code) =>
  request(`/coop/join/${encodeURIComponent(String(code || '').trim())}`)

// Devolve { adventure_id, joined, needs_character }. Com `heroId` (um dos heróis
// salvos de quem entra) vem também `hero: { applied, name, carried, message }`.
export const joinByCode = (code, heroId = '') =>
  request('/coop/join', {
    method: 'POST',
    body: { code: String(code || '').trim(), ...(heroId ? { hero_id: heroId } : {}) },
  })
