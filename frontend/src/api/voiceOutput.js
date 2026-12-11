import { request } from '../api.js'

// Velocidade e volume da voz de quem está logado (por usuário, no servidor).
export function fetchVoiceOutput() {
  return request('/settings/voice/me')
}

export function saveVoiceOutput(body) {
  return request('/settings/voice/me', { method: 'PUT', body })
}
