import { request } from '../api.js'

export function listQuests(id) {
  return request(`/adventures/${id}/sim/quests`)
}

export function createQuest(id, body) {
  return request(`/adventures/${id}/sim/quests`, { method: 'POST', body })
}

export function updateQuest(id, questId, body) {
  return request(`/adventures/${id}/sim/quests/${questId}`, { method: 'PATCH', body })
}

export function transitionQuest(id, questId, body) {
  return request(`/adventures/${id}/sim/quests/${questId}/transition`, { method: 'POST', body })
}

export function deleteQuest(id, questId) {
  return request(`/adventures/${id}/sim/quests/${questId}`, { method: 'DELETE' })
}

// Objetivos pessoais: cada jogador cria, conclui e apaga os próprios.
export function addGoal(id, body) {
  return request(`/adventures/${id}/sim/goals`, { method: 'POST', body })
}

export function finishGoal(id, goalId, done = true) {
  return request(`/adventures/${id}/sim/goals/${goalId}/done`, { method: 'POST', body: { done } })
}

export function deleteGoal(id, goalId) {
  return request(`/adventures/${id}/sim/goals/${goalId}`, { method: 'DELETE' })
}

export function createTrigger(id, body) {
  return request(`/adventures/${id}/sim/triggers`, { method: 'POST', body })
}

export function deleteTrigger(id, triggerId) {
  return request(`/adventures/${id}/sim/triggers/${triggerId}`, { method: 'DELETE' })
}

export function createEvent(id, body) {
  return request(`/adventures/${id}/sim/events`, { method: 'POST', body })
}

export function startEvent(id, eventId) {
  return request(`/adventures/${id}/sim/events/${eventId}/start`, { method: 'POST' })
}

export function deleteEvent(id, eventId) {
  return request(`/adventures/${id}/sim/events/${eventId}`, { method: 'DELETE' })
}

export function createArc(id, body) {
  return request(`/adventures/${id}/sim/arcs`, { method: 'POST', body })
}

export function revealArc(id, arcId, index = null) {
  return request(`/adventures/${id}/sim/arcs/${arcId}/reveal`, { method: 'POST', body: { index } })
}

export function setArcStatus(id, arcId, status) {
  return request(`/adventures/${id}/sim/arcs/${arcId}/status`, { method: 'PUT', body: { status } })
}

export function deleteArc(id, arcId) {
  return request(`/adventures/${id}/sim/arcs/${arcId}`, { method: 'DELETE' })
}

export function setSimOptions(id, body) {
  return request(`/adventures/${id}/sim/options`, { method: 'PUT', body })
}

export function createFaction(id, body) {
  return request(`/adventures/${id}/sim/factions`, { method: 'POST', body })
}

export function adjustFaction(id, factionId, delta) {
  return request(`/adventures/${id}/sim/factions/${factionId}/rep`, { method: 'POST', body: { delta } })
}

export function deleteFaction(id, factionId) {
  return request(`/adventures/${id}/sim/factions/${factionId}`, { method: 'DELETE' })
}
