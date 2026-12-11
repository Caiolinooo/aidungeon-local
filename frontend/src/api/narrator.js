import { request } from '../api.js'

// Perguntar ao narrador, fora da ficção. Não é um turno: nada é gravado no
// servidor; `history` leva de volta as últimas trocas desta sessão.
export function askNarrator(adventureId, question, history = []) {
  return request(`/adventures/${adventureId}/ask`, { method: 'POST', body: { question, history } })
}

// Três frases curtas para abrir a conversa com um NPC (só sugestão).
export function chatStarters(adventureId, cardId, { signal } = {}) {
  return request(`/adventures/${adventureId}/cards/${cardId}/chat/starters`, { signal })
}
