import { request } from '../api.js'

export function listEdits(adventureId) {
  return request(`/adventures/${adventureId}/edits`)
}

export function undoEdit(adventureId, editId) {
  return request(`/adventures/${adventureId}/edits/${editId}/undo`, { method: 'POST', body: {} })
}

export function listPlaytests(scenarioId) {
  return request(`/scenarios/${scenarioId}/playtests`)
}

export function createPlaytest(scenarioId, body = {}) {
  return request(`/scenarios/${scenarioId}/playtest`, { method: 'POST', body })
}

export function discardPlaytest(scenarioId, adventureId) {
  return request(`/scenarios/${scenarioId}/playtests/${adventureId}`, { method: 'DELETE' })
}

export function runPlaytest(scenarioId, adventureId, body = {}) {
  return request(`/scenarios/${scenarioId}/playtests/${adventureId}/run`, { method: 'POST', body })
}
