/** Rascunho do cenário: exportar (V38 e pacote), revisões e lixeira.
 * Rotas em backend/app/routes/scenario_drafts.py. Usa `request` de api.js.
 */
import { request } from '../api.js'

// `extension: false` deixa de fora o bloco com as seções que só existem neste jogo.
export const exportWorldV38 = (id, { extension = true } = {}) =>
  request(`/scenarios/${id}/world/export-v38${extension ? '' : '?extension=false'}`)
export const getScenarioPackage = (id) => request(`/scenarios/${id}/package`)
export const importScenarioPackage = (pkg) =>
  request('/scenarios/import-package', { method: 'POST', body: { package: pkg } })

export const listRevisions = (id) => request(`/scenarios/${id}/revisions`)
export const getRevision = (id, rev) => request(`/scenarios/${id}/revisions/${rev}`)
export const revisionDiff = (id, rev, against = 'previous') =>
  request(`/scenarios/${id}/revisions/${rev}/diff?against=${encodeURIComponent(against)}`)
export const restoreRevision = (id, rev) => request(`/scenarios/${id}/revisions/${rev}/restore`, { method: 'POST' })

export const listTrash = () => request('/scenarios/trash')
export const restoreScenario = (id) => request(`/scenarios/${id}/restore`, { method: 'POST' })
export const purgeScenario = (id) => request(`/scenarios/${id}/purge`, { method: 'DELETE' })

// Baixa um objeto como arquivo JSON, sem passar por servidor.
export function downloadJson(name, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
