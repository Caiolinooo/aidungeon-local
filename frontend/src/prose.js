// Formatação visual de prosa para leitura fluida na tela.
//
// Regra de ouro (v0.9.0): NUNCA quebrar frases no meio, em vírgulas ou por
// contagem arbitrária de caracteres (o antigo wrapLongChunk de 240 chars
// cortava orações pela metade). Quebras extras só ocorrem em limites reais
// de fim de período (. ! ?) quando um único bloco ultrapassa ~700 caracteres
// ou antes de um turno de diálogo com travessão após ponto final.

const WALL_THRESHOLD = 700

function formatParagraph(paragraph) {
  const trimmed = paragraph.trim()
  if (!trimmed) return ''

  // Separa diálogo com travessão colado logo após fim de frase em parágrafos longos
  let body = trimmed
  if (body.length > 360) {
    body = body.replace(/([.!?…]["”»]?)\s+(?=—\s*[A-ZÀ-Ý])/g, '$1\n\n')
  }

  // Se um único parágrafo ainda for um bloco maciço (> 700 chars), divide a cada
  // 3 frases completas (somente após . ! ? seguidos de espaço e letra maiúscula).
  if (body.length > WALL_THRESHOLD && !body.includes('\n\n')) {
    let sentenceCount = 0
    body = body.replace(/([.!?…]["”»]?)(\s+)(?=[A-ZÀ-Ý“"—])/g, (match, punct, space) => {
      sentenceCount += 1
      return sentenceCount % 3 === 0 ? `${punct}\n\n` : `${punct}${space}`
    })
  }

  return body
}

export function loosenProse(text) {
  if (!text) return text
  // Remove vazamento eventual de marcador de prompt no final e normaliza quebras
  const cleaned = String(text)
    .replace(/\r\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')

  return cleaned
    .split(/\n{2,}/)
    .map(formatParagraph)
    .filter(Boolean)
    .join('\n\n')
}

// Blocos da narração no estilo Voyage: parágrafo comum ou fala. Fala é o
// parágrafo que abre com aspas ou travessão, ou "Nome …: “…”". O nome de quem
// fala sai dos cards da cena (`names`), achado fora das aspas; sem nome
// conhecido a fala fica sem rótulo, nunca com um nome inventado.
const OPENS_SPEECH = /^\s*(?:[“"«‘]|[—–]\s?)/
const LEAD_SPEECH = /^([^“"«:\n]{1,80}):\s*[“"«]/
const QUOTED = /[“"«‘][^”"»’]*[”"»’]/g
const NOT_A_NAME = new Set(['unnamed', 'the', 'o', 'a', 'os', 'as', 'um', 'uma', 'el', 'la'])

function escapeRegex(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

// "Vora, a Caçadora" → ["Vora, a Caçadora", "Vora"]; "Marina Teste" → [..., "Marina"].
function nameForms(title) {
  const full = String(title || '').trim()
  if (!full) return []
  const head = full.split(',')[0].trim()
  const first = head.split(/\s+/)[0]
  const forms = [full, head]
  if (first.length >= 3 && /^\p{Lu}/u.test(first) && !NOT_A_NAME.has(first.toLowerCase())) forms.push(first)
  return [...new Set(forms)].sort((a, b) => b.length - a.length)
}

function speakerIn(text, names) {
  let best = null
  for (const title of names || []) {
    const label = String(title || '').split(',')[0].trim()
    for (const form of nameForms(title)) {
      const match = new RegExp(`(^|[^\\p{L}])${escapeRegex(form)}(?![\\p{L}])`, 'u').exec(text)
      if (match && (best === null || match.index < best.index)) best = { index: match.index, label }
    }
  }
  return best ? best.label : ''
}

// Texto fora das falas: sem o conteúdo entre aspas e, no travessão, só o que
// vem depois do segundo travessão ("— Não hoje — disse Vora.").
function attribution(paragraph) {
  const unquoted = paragraph.replace(QUOTED, ' ')
  if (/^\s*[—–]/.test(paragraph)) {
    const parts = paragraph.split(/\s[—–]\s?|^\s*[—–]\s?/)
    return parts.slice(2).join(' ') || ''
  }
  return unquoted
}

export function proseBlocks(text, names = []) {
  const loose = loosenProse(text)
  if (!loose) return []
  return loose.split(/\n{2,}/).map((paragraph) => {
    const lead = LEAD_SPEECH.exec(paragraph)
    if (lead) {
      const speaker = speakerIn(lead[1], names)
      // O rótulo já diz quem fala: a fala fica só com o que vem depois do ":".
      if (speaker) return { kind: 'dialogue', text: paragraph.slice(lead[0].length - 1), speaker }
    }
    if (OPENS_SPEECH.test(paragraph)) {
      return { kind: 'dialogue', text: paragraph, speaker: speakerIn(attribution(paragraph), names) }
    }
    return { kind: 'narration', text: paragraph }
  })
}
