// Mídia das fichas no editor de cenário: quais fichas recebem arte, estado da
// fila e como o resultado volta para o formulário. Sem DOM, para testar.

const LOCATION_TYPES = new Set(['location', 'lugar', 'local', 'place', 'locais', 'lugares', 'cidade', 'regiao'])
const CHARACTER_TYPES = new Set(['character', 'personagem', 'npc', 'pessoa', 'char', 'personagens'])

function fold(text) {
  return String(text || '').normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase()
}

// Mesma chave de backend/app/world_media.card_key.
export function cardKey(title) {
  return fold(title).trim().replace(/\s+/g, ' ').slice(0, 120)
}

// 'portrait' (personagem), 'location' (lugar) ou '' (ficha sem arte).
export function cardMediaKind(type) {
  const key = fold(type).trim()
  if (LOCATION_TYPES.has(key)) return 'location'
  if (CHARACTER_TYPES.has(key)) return 'portrait'
  return ''
}

export function isActive(job) {
  return job?.status === 'pending' || job?.status === 'running'
}

export function hasActive(jobs) {
  return (jobs || []).some(isActive)
}

// Pedido que vale para a ficha: o ativo, senão o mais recente.
export function jobForCard(jobs, title) {
  const key = cardKey(title)
  if (!key) return null
  const mine = (jobs || []).filter((job) => job.ref === key)
  return mine.find(isActive) || mine.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0] || null
}

const STATUS_TEXT = {
  pending: 'na fila',
  running: 'pintando…',
  done: 'pronta',
  error: 'falhou',
  canceled: 'cancelada',
}

export function jobStatusText(job) {
  if (!job) return ''
  if (job.status === 'error') return `falhou: ${job.error || 'erro ao gerar'}`
  return STATUS_TEXT[job.status] || job.status
}

// Linhas da fila visível: ativas na ordem de execução, depois as últimas concluídas.
export function queueRows(jobs, { recent = 4 } = {}) {
  const rows = (jobs || []).filter((job) => job.status !== 'canceled' || job.error !== 'superseded')
  const active = rows.filter(isActive)
  const finished = rows.filter((job) => !isActive(job)).slice(0, recent)
  return [...active, ...finished].map((job) => ({
    id: job.id,
    title: job.payload?.title || job.ref,
    kind: job.payload?.kind === 'location' ? 'Local' : 'Retrato',
    status: job.status,
    text: jobStatusText(job),
    cancelable: isActive(job),
  }))
}

export function queueSummary(jobs) {
  const active = (jobs || []).filter(isActive).length
  if (!active) return 'Nenhuma imagem na fila.'
  return active === 1 ? '1 imagem na fila. Pode continuar editando.' : `${active} imagens na fila. Pode continuar editando.`
}

// Pedidos que terminaram entre duas leituras da fila, com a imagem pronta.
export function newlyDone(before, after) {
  const seen = new Map((before || []).map((job) => [job.id, job.status]))
  return (after || []).filter((job) => (
    job.status === 'done' && job.result?.image?.id && seen.has(job.id) && seen.get(job.id) !== 'done'
  ))
}

// Grava a imagem na ficha do formulário que tem este título.
export function applyCardImage(cards, title, imageId) {
  const key = cardKey(title)
  if (!key) return cards
  let changed = false
  const next = (cards || []).map((card) => {
    if (cardKey(card?.title) !== key || (card.image_id || '') === (imageId || '')) return card
    changed = true
    const copy = { ...card }
    if (imageId) copy.image_id = imageId
    else delete copy.image_id
    return copy
  })
  return changed ? next : cards
}

export function mediaErrorText(error) {
  if (error?.code === 'image_disabled') return 'A geração de imagens está desligada nas Configurações.'
  if (error?.code === 'image_too_large') return 'A imagem passa de 8 MB.'
  if (error?.code === 'invalid_image') return 'Envie uma imagem JPEG, PNG ou WebP.'
  return error?.message || 'Não foi possível mudar a imagem da ficha.'
}
