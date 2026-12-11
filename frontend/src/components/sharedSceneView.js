// Trecho compartilhado: faixa de turnos, linhas do replay e a composição da
// imagem para baixar. Puro (sem DOM): o canvas recebe só o resultado.

export const QUICK_RANGES = [3, 5, 10]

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
