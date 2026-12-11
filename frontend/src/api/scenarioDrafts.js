/** Rascunho do cenário: exportar (V38 e pacote), revisões e lixeira.
 * Rotas em backend/app/routes/scenario_drafts.py. Usa `request` de api.js.
 */
import { API_BASE, ApiError, notifyUnauthorized, request } from '../api.js'
import { getToken } from '../auth.js'

// `extension: false` deixa de fora o bloco com as seções que só existem neste jogo.
export const exportWorldV38 = (id, { extension = true } = {}) =>
  request(`/scenarios/${id}/world/export-v38${extension ? '' : '?extension=false'}`)
export const getScenarioPackage = (id) => request(`/scenarios/${id}/package`)
export const importScenarioPackage = (pkg) =>
  request('/scenarios/import-package', { method: 'POST', body: { package: pkg } })

// Pacote completo (.zip com imagens, capa, trilha e vozes). Download autenticado:
// uma âncora não leva o header Bearer.
export async function downloadScenarioPackageFile(id) {
  const token = getToken()
  let res
  try {
    res = await fetch(`${API_BASE}/api/scenarios/${id}/package/file`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
  } catch {
    throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
  }
  if (!res.ok) {
    if (res.status === 401) notifyUnauthorized()
    let message = `Não deu para baixar o pacote (${res.status})`
    let code = 'http_error'
    try {
      const data = await res.json()
      message = data?.error?.message || message
      code = data?.error?.code || code
    } catch { /* corpo não-JSON */ }
    throw new ApiError(res.status, code, message)
  }
  return res.blob()
}

export function importScenarioPackageFile(file) {
  const body = new FormData()
  body.append('file', file)
  return request('/scenarios/import-package/file', { method: 'POST', body })
}

// Cópia no servidor: leva o mundo, o arquivo de origem, a arte, a capa e a trilha.
// `fields` são os campos do formulário ainda não salvos.
export const duplicateScenario = (id, { title, fields } = {}) =>
  request(`/scenarios/${id}/duplicate`, { method: 'POST', body: { ...(title ? { title } : {}), ...(fields ? { fields } : {}) } })

export function downloadBlob(name, blob) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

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
