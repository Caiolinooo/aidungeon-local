import { request } from '../api.js'

export function listMods(q = '') {
  const params = new URLSearchParams()
  if (q) params.set('q', q)
  const suffix = params.toString()
  return request(`/mods${suffix ? `?${suffix}` : ''}`)
}

export function getMod(modId) {
  return request(`/mods/${modId}`)
}

export function getModVersion(modId, versionId) {
  return request(`/mods/${modId}/versions/${versionId}`)
}

export function publishMod(body) {
  return request('/mods', { method: 'POST', body })
}

export function publishModVersion(modId, body) {
  return request(`/mods/${modId}/versions`, { method: 'POST', body })
}

export function listAdventureMods(adventureId) {
  return request(`/adventures/${adventureId}/mods`)
}

export function applyMod(adventureId, modVersionId) {
  return request(`/adventures/${adventureId}/mods`, {
    method: 'POST',
    body: { mod_version_id: modVersionId },
  })
}

export function enableAdventureMod(adventureId, versionId) {
  return request(`/adventures/${adventureId}/mods/${versionId}/enable`, { method: 'POST', body: {} })
}

export function disableAdventureMod(adventureId, versionId) {
  return request(`/adventures/${adventureId}/mods/${versionId}/disable`, { method: 'POST', body: {} })
}

export function removeAdventureMod(adventureId, versionId) {
  return request(`/adventures/${adventureId}/mods/${versionId}`, { method: 'DELETE' })
}

export function updateMod(modId, body) {
  return request(`/mods/${modId}`, { method: 'PATCH', body })
}

export function generateMod(body) {
  return request('/mods/generate', { method: 'POST', body })
}

export function getModTargets(modId) {
  return request(`/mods/${modId}/targets`)
}

export function listScenarioMods(scenarioId) {
  return request(`/scenarios/${scenarioId}/mods`)
}

export function addScenarioMod(scenarioId, modVersionId) {
  return request(`/scenarios/${scenarioId}/mods`, {
    method: 'POST',
    body: { mod_version_id: modVersionId },
  })
}

export function removeScenarioMod(scenarioId, versionId) {
  return request(`/scenarios/${scenarioId}/mods/${versionId}`, { method: 'DELETE' })
}

export function importVoyageMod(body) {
  return request('/mods/voyage/import', { method: 'POST', body })
}

export function getVoyageKey() {
  return request('/voyage/key')
}

export function saveVoyageKey(key) {
  return request('/voyage/key', { method: 'PUT', body: { key } })
}

export function previewAdventureMod(adventureId, modVersionId) {
  return request(`/adventures/${adventureId}/mods/preview`, { method: 'POST', body: { mod_version_id: modVersionId } })
}

export function reorderAdventureMods(adventureId, order) {
  return request(`/adventures/${adventureId}/mods/reorder`, { method: 'POST', body: { order } })
}

export function updateAdventureMod(adventureId, versionId) {
  return request(`/adventures/${adventureId}/mods/${versionId}/update`, { method: 'POST', body: {} })
}

export function rollbackAdventureMod(adventureId, versionId) {
  return request(`/adventures/${adventureId}/mods/${versionId}/rollback`, { method: 'POST', body: {} })
}

export function previewScenarioMod(scenarioId, modVersionId) {
  return request(`/scenarios/${scenarioId}/mods/preview`, { method: 'POST', body: { mod_version_id: modVersionId } })
}

export function reorderScenarioMods(scenarioId, order) {
  return request(`/scenarios/${scenarioId}/mods/reorder`, { method: 'POST', body: { order } })
}

export function updateScenarioMod(scenarioId, versionId) {
  return request(`/scenarios/${scenarioId}/mods/${versionId}/update`, { method: 'POST', body: {} })
}

export function rollbackScenarioMod(scenarioId, versionId) {
  return request(`/scenarios/${scenarioId}/mods/${versionId}/rollback`, { method: 'POST', body: {} })
}

export function duplicateMod(modId) {
  return request(`/mods/${modId}/duplicate`, { method: 'POST', body: {} })
}

export function deleteMod(modId) {
  return request(`/mods/${modId}`, { method: 'DELETE' })
}
