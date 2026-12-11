// Trecho compartilhado: faixa de turnos, linhas do replay e a composição da
// imagem para baixar. Puro (sem DOM): o canvas recebe só o resultado.

export const QUICK_RANGES = [3, 5, 10]

// Regra da mesa para quem joga sem ser o dono (scene_share.py).
export const PLAYER_RULES = [
  { value: 'off', label: 'Não podem compartilhar' },
  { value: 'accounts', label: 'Podem, só para contas deste servidor' },
  { value: 'public', label: 'Podem, inclusive com link público' },
]

// O que a caixa mostra a quem abriu: dono cria qualquer trecho; quem joga,
// só cenas de que participou, enquanto a regra da mesa deixar.
export function shareScope(meta) {
  const owner = meta?.is_owner !== false
  const canShare = owner || meta?.can_share !== false
  return {
    owner,
    canShare,
    canPublic: owner || meta?.can_public === true,
    hasTurns: meta?.last_seq != null,
    intro: owner
      ? 'O link mostra só os turnos escolhidos: texto, quem fala e as imagens de cena deles. '
        + 'Fichas, memória, o resto da história e o chat da mesa ficam de fora.'
      : 'Você compartilha cenas de que participou: o trecho precisa ter pelo menos uma ação sua '
        + 'e começa depois que você entrou na mesa. O dono da mesa é avisado e pode revogar o link.',
    blocked: canShare ? '' : 'O dono da mesa desligou o compartilhamento de cenas pelos jogadores.',
    empty: owner
      ? 'Esta aventura ainda não tem turnos para compartilhar.'
      : 'Ainda não há turnos desde que você entrou na mesa.',
  }
}

// Segunda linha de cada link ativo.
export function shareLinkNote(share, { owner = true } = {}) {
  const parts = [rangeLabel(share.from_seq, share.to_seq)]
  if (share.paused) parts.push('pausado pela regra da mesa')
  else parts.push(share.public ? 'público' : 'só contas do servidor')
  if (owner && share.created_by && !share.mine) parts.push(`por ${share.created_by}`)
  return parts.join(' · ')
}

// O botão "Tornar público" só aparece quando o servidor aceitaria.
export function canTogglePublic(share) {
  if (share.paused) return false
  return Boolean(share.public) || share.can_public !== false
}

// Faixa válida dentro da aventura e do limite do servidor.
export function clampRange(from, to, first, last, max = 60) {
  const lo = Number.isFinite(Number(first)) ? Number(first) : 0
  const hi = Number.isFinite(Number(last)) ? Number(last) : lo
  let a = Math.min(hi, Math.max(lo, Math.round(Number(from)) || lo))
  let b = Math.min(hi, Math.max(lo, Math.round(Number(to)) || lo))
  if (b < a) [a, b] = [b, a]
  if (b - a + 1 > max) a = b - max + 1
  return { from: a, to: b }
}

export function lastTurns(count, first, last, max = 60) {
  return clampRange(Number(last) - Number(count) + 1, last, first, last, max)
}

export function rangeLabel(from, to) {
  const n = Number(to) - Number(from) + 1
  if (n <= 1) return `Turno ${from}`
  return `Turnos ${from} a ${to} (${n} turnos)`
}

// Cada parágrafo vira uma linha do replay; a imagem do turno acompanha o
// primeiro parágrafo e vale até outro turno trazer a sua.
export function sceneLines(beats) {
  const out = []
  let image = (beats || []).find((beat) => beat?.image_id)?.image_id || null
  for (const beat of beats || []) {
    if (beat?.image_id) image = beat.image_id
    const parts = String(beat?.text || '').split(/\n\s*\n|\n/).map((part) => part.trim()).filter(Boolean)
    parts.forEach((text, index) => {
      out.push({
        key: `${beat.seq}:${index}`,
        seq: beat.seq,
        kind: beat.kind,
        speaker: beat.speaker || '',
        showSpeaker: index === 0,
        text,
        imageId: image,
      })
    })
  }
  return out
}

export function imageIds(beats) {
  return [...new Set((beats || []).map((beat) => beat?.image_id).filter(Boolean))]
}

export function shareUrl(origin, path) {
  return `${String(origin || '').replace(/\/+$/, '')}${path}`
}

// Quebra por palavras com a medida do canvas (`measure(texto) → largura`).
export function wrapText(text, maxWidth, measure) {
  const lines = []
  for (const paragraph of String(text || '').split('\n')) {
    let line = ''
    for (const word of paragraph.split(/\s+/).filter(Boolean)) {
      const next = line ? `${line} ${word}` : word
      if (line && measure(next) > maxWidth) {
        lines.push(line)
        line = word
      } else {
        line = next
      }
    }
    if (line) lines.push(line)
  }
  return lines
}

// Texto do cartão: o que cabe em `maxLines`, com reticências no corte.
export function cardText(lines, { maxWidth, maxLines, measure }) {
  const out = []
  let cut = false
  for (const line of lines || []) {
    const prefix = line.kind === 'player' ? `${line.speaker || 'Jogador'}: ` : ''
    const wrapped = wrapText(`${prefix}${line.text}`, maxWidth, measure)
    for (const text of wrapped) {
      if (out.length >= maxLines) {
        cut = true
        break
      }
      out.push({ text, player: line.kind === 'player' })
    }
    if (cut) break
    if (out.length < maxLines) out.push({ text: '', player: false })
  }
  while (out.length && !out[out.length - 1].text) out.pop()
  if (cut && out.length) {
    const last = out[out.length - 1]
    last.text = `${last.text.replace(/[\s.,;:!?…]+$/, '')}…`
  }
  return out
}

export function downloadName(title) {
  const slug = String(title || 'cena').toLowerCase().normalize('NFD')
    .replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
  return `${slug || 'cena'}.png`
}
