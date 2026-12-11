// Editor de vozes do mundo (editor de cenário): linhas do formulário, o que
// falta para gravar e o corpo do PUT /scenarios/{id}/world-voices. Só lógica,
// testada em frontend/tests/worldVoicesEditorView.test.js.

export const MAX_VOICES = 60
export const MAX_TAGS = 8
export const SPEED_MIN = 0.5
export const SPEED_MAX = 2
export const SPEED_STEP = 0.05

let seq = 0

function nextKey() {
  seq += 1
  return `voz-${seq}`
}

export function clampVoiceSpeed(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return 1
  return Math.round(Math.min(SPEED_MAX, Math.max(SPEED_MIN, n)) * 100) / 100
}

export function speedText(value) {
  return `${String(clampVoiceSpeed(value)).replace('.', ',')}×`
}

// Mesmo id que o servidor dá a uma voz sem id (world_voices.clean_id).
export function voiceIdFor(name) {
  return String(name || '')
    .normalize('NFD').replace(/[̀-ͯ]/g, '')
    .toLowerCase().trim()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40)
}

export function cleanTags(tags) {
  const out = []
  for (const raw of tags || []) {
    const tag = String(raw || '').split(/\s+/).filter(Boolean).join(' ').toLowerCase().slice(0, 24)
    if (tag && !out.includes(tag)) out.push(tag)
  }
  return out.slice(0, MAX_TAGS)
}

// "Feminina, idosa; rouca" → ['feminina', 'idosa', 'rouca']
export function parseTags(text) {
  return cleanTags(String(text || '').split(/[,;\n]/))
}

export function toggleRowTag(tags, tag) {
  const list = cleanTags(tags)
  return list.includes(tag) ? list.filter((item) => item !== tag) : cleanTags([...list, tag])
}

// Etiquetas sugeridas (gênero, idade, tom) mais as que esta voz já tem.
export function tagChoices(groups, tags) {
  const known = []
  for (const id of ['genero', 'idade', 'tom']) for (const tag of groups?.[id] || []) known.push(tag)
  const own = cleanTags(tags).filter((tag) => !known.includes(tag))
  return [...known, ...own]
}

export function rowsFromVoices(voices) {
  return (voices || []).map((voice) => ({
    key: nextKey(),
    id: voice.id || '',
    name: voice.name || '',
    voice: voice.voice || '',
    speed: clampVoiceSpeed(voice.speed ?? 1),
    tags: cleanTags(voice.tags),
    voyage_id: voice.voyage_id || '',
  }))
}

export function newRow(options) {
  return { key: nextKey(), id: '', name: '', voice: options?.[0]?.id || '', speed: 1, tags: [], voyage_id: '' }
}

export function patchRow(rows, key, patch) {
  return rows.map((row) => (row.key === key ? { ...row, ...patch } : row))
}

export function removeRow(rows, key) {
  return rows.filter((row) => row.key !== key)
}

// Id que a linha terá no mundo: o que já tinha, ou o do nome.
export function rowId(row) {
  return row.id || voiceIdFor(row.name)
}

// O que falta, por linha: { [key]: 'texto curto' }. Vazio: pode gravar.
export function rowProblems(rows) {
  const problems = {}
  const seen = new Map()
  for (const row of rows || []) {
    const id = rowId(row)
    if (!String(row.name || '').trim()) problems[row.key] = 'Dê um nome à voz.'
    else if (!id) problems[row.key] = 'Use letras ou números no nome.'
    else if (!row.voice) problems[row.key] = 'Escolha a voz do servidor.'
    else if (seen.has(id)) problems[row.key] = `Já existe uma voz chamada assim (${seen.get(id)}).`
    if (id && !seen.has(id)) seen.set(id, String(row.name || '').trim())
  }
  return problems
}

export function canAdd(rows) {
  return (rows || []).length < MAX_VOICES
}

export function payload(rows) {
  return (rows || []).map((row) => {
    const out = {
      name: String(row.name || '').trim(),
      voice: row.voice,
      speed: clampVoiceSpeed(row.speed),
      tags: cleanTags(row.tags),
    }
    if (row.id) out.id = row.id
    if (row.voyage_id) out.voyage_id = row.voyage_id
    return out
  })
}

function comparable(rows) {
  return JSON.stringify(payload(rows).map((row) => ({ ...row, id: row.id || '' })))
}

export function isDirty(rows, saved) {
  return comparable(rows) !== comparable(saved)
}

// Opções do seletor de voz do servidor: presets, clones do autor e, se a voz
// gravada não existe mais, ela mesma marcada como ausente.
export function serverVoiceOptions(options, current) {
  const list = (options || []).map((item) => ({ id: item.id, name: item.name || item.id }))
  if (current && !list.some((item) => item.id === current)) {
    list.push({ id: current, name: `${current} (não está no servidor de voz)`, missing: true })
  }
  return list
}

export function countText(rows) {
  const n = (rows || []).length
  if (n === 0) return 'Nenhuma voz declarada.'
  return n === 1 ? '1 voz' : `${n} vozes`
}

// Frase de amostra na voz: o próprio nome, para reconhecer quem fala.
export function sampleDescription(row) {
  const name = String(row?.name || '').trim()
  return name ? `Olá. Eu sou ${name}, e é assim que eu falo neste mundo.` : ''
}
