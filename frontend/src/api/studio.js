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

export function previewWorldUpdate(adventureId) {
  return request(`/adventures/${adventureId}/sim/world/preview`, { method: 'POST', body: {} })
}

export function applyWorldUpdate(adventureId) {
  return request(`/adventures/${adventureId}/sim/world/update`, { method: 'POST', body: {} })
}

export function worldSchema() {
  return request('/scenarios/world/schema')
}

export function askWorldAssist(scenarioId, body) {
  return request(`/scenarios/${scenarioId}/world/assist`, { method: 'POST', body })
}

export function applyWorldAssist(scenarioId, body) {
  return request(`/scenarios/${scenarioId}/world/assist/apply`, { method: 'POST', body })
}

export function listWorldAssist(scenarioId) {
  return request(`/scenarios/${scenarioId}/world/assist/log`)
}

export function undoWorldAssist(scenarioId, entryId) {
  return request(`/scenarios/${scenarioId}/world/assist/log/${entryId}/undo`, { method: 'POST', body: {} })
}

export function askSaveAssist(adventureId, text) {
  return request(`/adventures/${adventureId}/assistant`, { method: 'POST', body: { request: text } })
}

export function applySaveAssist(adventureId, changes) {
  return request(`/adventures/${adventureId}/assistant/apply`, { method: 'POST', body: { changes } })
}
