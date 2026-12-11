import { request } from '../api.js'

export function getScenarioWorld(id) {
  return request(`/scenarios/${id}/world`)
}

// `etag` é o que o GET devolveu: se alguém salvou no meio, o servidor responde 412.
export function putScenarioWorld(id, config, etag) {
  return request(`/scenarios/${id}/world`, {
    method: 'PUT', body: { config }, headers: etag ? { 'If-Match': `"${etag}"` } : undefined,
  })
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
