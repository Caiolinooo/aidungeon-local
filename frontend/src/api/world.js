import { request } from '../api.js'

export function getScenarioWorld(id) {
  return request(`/scenarios/${id}/world`)
}

export function putScenarioWorld(id, config) {
  return request(`/scenarios/${id}/world`, { method: 'PUT', body: { config } })
}

export function validateWorld(config) {
  return request('/scenarios/world/validate', { method: 'POST', body: { config } })
}

export function worldTemplate() {
  return request('/scenarios/world/template')
}

export function applyAdventureWorld(id, config) {
  return request(`/adventures/${id}/sim/world`, { method: 'POST', body: { config } })
}
