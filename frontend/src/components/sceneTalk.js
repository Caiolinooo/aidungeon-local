// Regras puras da cena estilo Voyage: o que um clique no retrato faz, como
// mostrar a conversa privada e onde o jogador retoma (replay e rascunho).
// Sem React, para os testes do node --test.

function sheetStatus(card) {
  const sheet = card?.sheet
  if (sheet && typeof sheet === 'object') return String(sheet.status || '')
  try {
    return String(JSON.parse(sheet || '{}')?.status || '')
  } catch {
    return ''
  }
}

// O servidor recusa conversa com quem está morto ou sumido (npc_life._can_act).
const SILENT = new Set(['dead', 'missing'])

// Clique num cartão da fileira: a sua ficha, conversa com um NPC, ou a ficha
// de outro jogador (não se conversa em privado com pessoas reais) ou de quem
// não pode falar agora.
export function castCardAction(card, playerCardId = '') {
  if (!card || typeof card !== 'object') return 'none'
  if (playerCardId && card.id === playerCardId) return 'character'
  if (card.player_username) return 'sheet'
  if (card.type && card.type !== 'character') return 'sheet'
  if (SILENT.has(sheetStatus(card))) return 'sheet'
  return 'talk'
}

// Por que não dá para conversar com este NPC: 'morto', 'sumido' ou '' (pode).
const SILENT_REASON = { dead: 'morto', missing: 'sumido' }
export function silentReason(card) {
  return SILENT_REASON[sheetStatus(card)] || ''
}

// Rótulo acessível do cartão: diz o que o clique faz.
export function castCardLabel(card, action) {
  const name = String(card?.title || 'Sem título').split(',')[0].trim() || 'Sem título'
  if (action === 'character') return `${name}, você. Abrir sua ficha`
  if (action === 'talk') return `Conversar com ${name}, sem gastar turno`
  return `${name}. Abrir a ficha`
}

// Cada linha salva é "Fulano: fala\nNPC: resposta". Vira blocos com o nome.
export function chatBlocks(lines, npcTitle = '') {
  const out = []
  const npc = String(npcTitle || '').trim()
  for (const raw of Array.isArray(lines) ? lines : []) {
    const text = String(raw ?? '')
    const cut = npc ? text.indexOf(`\n${npc}: `) : -1
    const parts = cut >= 0 ? [text.slice(0, cut), text.slice(cut + 1)] : [text]
    for (const part of parts) {
      const match = /^([^:\n]{1,80}):\s([\s\S]*)$/.exec(part)
      if (match) out.push({ speaker: match[1].trim(), text: match[2].trim(), npc: match[1].trim() === npc })
      else if (part.trim()) out.push({ speaker: '', text: part.trim(), npc: false })
    }
  }
  return out
}

// Enter envia; Shift+Enter quebra a linha; composição (IME) não envia.
export function chatKeySends(event = {}) {
  if (event.key !== 'Enter') return false
  if (event.shiftKey || event.isComposing || event.keyCode === 229) return false
  return true
}

function storage() {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

function read(key) {
  try {
    return storage()?.getItem(key) ?? null
  } catch {
    return null
  }
}

function write(key, value) {
  try {
    const store = storage()
    if (!store) return
    if (value == null || value === '') store.removeItem(key)
    else store.setItem(key, value)
  } catch { /* navegador sem armazenamento: só não lembra */ }
}

const NOVEL_KEY = (id) => `aidl:novel:${id}`
const DRAFT_KEY = (id) => `aidl:draft:${id}`

// Onde o replay estava. Guarda o seq do beat (estável quando chegam turnos
// novos), não o índice.
// Sem beat (ou no último), apaga: quem está na cena atual segue nela quando
// chegarem turnos novos.
export function saveNovelSpot(adventureId, beat) {
  if (!adventureId) return
  if (!beat) return write(NOVEL_KEY(adventureId), null)
  write(NOVEL_KEY(adventureId), JSON.stringify({ seq: beat.seq ?? null, key: beat.key ?? null }))
}

export function loadNovelSpot(adventureId) {
  if (!adventureId) return null
  try {
    const parsed = JSON.parse(read(NOVEL_KEY(adventureId)) || 'null')
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}

// Cursor ao abrir o replay: o beat lembrado, se ainda existe; senão, o
// último beat (a cena atual), como quem volta à mesa.
export function resumeCursor(spot, beats) {
  const list = Array.isArray(beats) ? beats : []
  if (list.length === 0) return { index: 0, rejected: '' }
  if (spot) {
    const byKey = spot.key != null ? list.findIndex((beat) => beat.key === spot.key) : -1
    const bySeq = byKey < 0 && spot.seq != null ? list.findIndex((beat) => beat.seq === spot.seq) : -1
    const found = byKey >= 0 ? byKey : bySeq
    if (found >= 0) return { index: found, rejected: '' }
  }
  return { index: list.length - 1, rejected: '' }
}

// Rascunho do compositor por aventura: fechar a aba e voltar amanhã não perde o texto.
export function loadDraft(adventureId) {
  if (!adventureId) return ''
  const raw = read(DRAFT_KEY(adventureId))
  return typeof raw === 'string' ? raw.slice(0, 4000) : ''
}

export function saveDraft(adventureId, text) {
  if (!adventureId) return
  write(DRAFT_KEY(adventureId), String(text ?? '').slice(0, 4000) || null)
}
