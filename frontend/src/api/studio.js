import { request } from '../api.js'

export function listEdits(adventureId) {
  return request(`/adventures/${adventureId}/edits`)
}

export function undoEdit(adventureId, editId) {
  return request(`/adventures/${adventureId}/edits/${editId}/undo`, { method: 'POST', body: {} })
}
