/** Pacote nativo da aventura: salvar, restaurar e duplicar. Usa `request` de
 * api.js — não editar api.js. Formato e limites: backend/app/portability.py.
 */

import { API_BASE, ApiError, notifyUnauthorized, request } from '../api.js'
import { getToken } from '../auth.js'

// Download autenticado (âncoras não levam o header Bearer).
export async function downloadPackage(id, { media = true, voices = true } = {}) {
  const params = new URLSearchParams({ media: String(media), voices: String(voices) })
  const token = getToken()
  let res
  try {
    res = await fetch(`${API_BASE}/api/adventures/${id}/package?${params}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
  } catch {
    throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
  }
  if (!res.ok) {
    if (res.status === 401) notifyUnauthorized()
    let message = `Falha ao salvar o pacote (${res.status})`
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

export function duplicateAdventure(id, title) {
  return request(`/adventures/${id}/duplicate`, { method: 'POST', body: title ? { title } : {} })
}

// Aceita o pacote nativo e o ZIP do AI Dungeon; o backend reconhece pelo manifest.
export function importAnyBackup(file) {
  const fd = new FormData()
  fd.append('file', file)
  return request('/import/package', { method: 'POST', body: fd })
}

const OMITTED = {
  private_identity: 'pessoa real ou identidade privada',
  foreign_owner: 'clone de voz de outra conta',
  media_off: 'mídia desligada no salvamento',
  voices_off: 'vozes desligadas no salvamento',
  missing_file: 'arquivo não estava no disco',
  missing_or_foreign: 'arquivo ausente ou de outra ficha',
  missing: 'não existia mais',
  too_large: 'acima do limite de tamanho',
  unsupported_type: 'tipo de arquivo não suportado',
}
const KIND = { image: 'Imagem', reference: 'Foto de referência', voice: 'Voz' }

/** Relatório único para a tela de importação, nos dois formatos. */
export function importSummary(report) {
  if (!report || report.multi) return null
  if (!report.native) {
    return {
      title: report.title,
      adventureId: report.adventure_id,
      stats: [
        ['ações', report.actions_imported ?? 0],
        ['fichas', report.cards_imported ?? 0],
        ['memórias', report.memories_imported ?? 0],
      ],
      warnings: report.warnings || [],
    }
  }
  const counts = report.counts || {}
  const omitted = (report.omitted || []).map((o) => {
    const who = o.card ? ` (${o.card})` : ''
    return `${KIND[o.kind] || o.kind}${who} ficou fora: ${OMITTED[o.reason] || o.reason}`
  })
  return {
    title: report.title,
    adventureId: report.id,
    stats: [
      ['ações', counts.actions ?? 0],
      ['fichas', counts.story_cards ?? 0],
      ['memórias de NPC', counts.npc_memories ?? 0],
      ['imagens', counts.image_files ?? 0],
    ],
    warnings: [...(report.warnings || []), ...omitted],
  }
}
