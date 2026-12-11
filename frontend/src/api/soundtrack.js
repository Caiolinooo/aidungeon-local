/** Trilha no servidor: faixas por mundo e por campanha, música gerada e
 * vozes do mundo. Usa `request` de api.js — não editar api.js.
 */

import { request } from '../api.js'
import { fetchBlob } from './media.js'

const base = (scope, id) => `/${scope === 'scenario' ? 'scenarios' : 'adventures'}/${id}/soundtrack`

// scope: 'adventure' | 'scenario'. A campanha devolve também world_tracks e now.
export function getSoundtrack(scope, id, { signal } = {}) {
  return request(base(scope, id), { signal })
}

export function uploadTrack(scope, id, file, { name = '', use = '', duration = null } = {}) {
  const form = new FormData()
  form.append('file', file, file.name || 'faixa')
  form.append('name', name)
  form.append('use', use)
  if (duration) form.append('duration', String(duration))
  return request(`${base(scope, id)}/tracks`, { method: 'POST', body: form })
}

export function generateTrack(scope, id, { prompt, name = '', seconds = null }) {
  return request(`${base(scope, id)}/generate`, { method: 'POST', body: { prompt, name, seconds } })
}

export function patchTrack(trackId, patch) {
  return request(`/soundtrack/tracks/${trackId}`, { method: 'PATCH', body: patch })
}

export function deleteTrack(trackId) {
  return request(`/soundtrack/tracks/${trackId}`, { method: 'DELETE' })
}

export function fetchTrackFile(trackId) {
  return fetchBlob(`/soundtrack/tracks/${trackId}/file`)
}

export function getMusicSettings() {
  return request('/settings/music')
}

export function putMusicSettings(endpoint) {
  return request('/settings/music', { method: 'PUT', body: { endpoint } })
}

export function getWorldVoices(scope, id, { signal } = {}) {
  return request(`/${scope === 'scenario' ? 'scenarios' : 'adventures'}/${id}/world-voices`, { signal })
}

// Grava o elenco inteiro de vozes do mundo (editor de cenário).
export function putWorldVoices(scenarioId, voices) {
  return request(`/scenarios/${scenarioId}/world-voices`, { method: 'PUT', body: { voices } })
}
