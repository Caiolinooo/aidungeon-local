// Falas da cena enquanto o narrador ainda escreve (Play → Cena).
//
// O turno chega aos poucos pelo stream. Cada fala — entre aspas ou em linha de
// travessão, o mesmo recorte de backend/app/voice_plan.py — vira um botão de
// ouvir assim que está completa no texto, sem esperar o fim do turno. Quem
// fala (a voz do card do NPC) vem do plano de vozes do servidor, pedido só
// para o trecho daquela fala.
//
// `createSpeechOnce` guarda o plano e o áudio já pedidos: ouvir de novo a
// mesma fala, durante o turno ou depois dele, não pede nada outra vez.
// Sem React, para os testes do node --test.

const QUOTE = /"([^"\n]{1,2000})"|“([^”\n]{1,2000})”|«([^»\n]{1,2000})»/g
const DASH_LINE = /^[ \t]*[—–―][ \t]*(\S.*)$/gm
// Dentro da linha de travessão, " — " separa a fala da marcação do narrador.
const DASH_SPLIT = /\s+[—–―]\s*/g
const SENTENCE_END = /[.!?…\n]/
// Quem falou costuma vir logo depois da fala ("…", disse Marina): a fala só
// fica pronta quando essa frase fechou, ou quando já passou texto bastante.
const AFTER_CHARS = 120
const CLOSERS = '"”»,.!?… \t'
const LABEL_CHARS = 38

function squash(text) {
  return String(text || '').replace(/\s+/g, ' ').trim()
}

function hasWord(text) {
  return /[\p{L}\p{N}]/u.test(text)
}

// (início, fim) de cada fala, sem as aspas, na ordem do texto. Linha de
// travessão que ainda não acabou (`lineEnd` no fim do texto) fica marcada.
function speechSpans(text) {
  const spans = []
  for (const match of text.matchAll(QUOTE)) {
    const inner = match[1] ?? match[2] ?? match[3]
    const start = match.index + 1
    spans.push({ start, end: start + inner.length, lineEnd: -1 })
  }
  const quoted = spans.map((span) => span.start)
  for (const match of text.matchAll(DASH_LINE)) {
    const lineEnd = match.index + match[0].length
    const lineStart = lineEnd - match[1].length
    // A linha já tem aspas: valem as aspas.
    if (quoted.some((start) => start >= lineStart && start < lineEnd)) continue
    const line = text.slice(lineStart, lineEnd)
    let cursor = 0
    let speaking = true
    for (const sep of line.matchAll(DASH_SPLIT)) {
      if (speaking && sep.index > cursor) {
        spans.push({ start: lineStart + cursor, end: lineStart + sep.index, lineEnd })
      }
      cursor = sep.index + sep[0].length
      speaking = !speaking
    }
    if (speaking && line.length > cursor) {
      spans.push({ start: lineStart + cursor, end: lineEnd, lineEnd })
    }
  }
  return spans.sort((a, b) => a.start - b.start)
}

// Onde acaba o trecho que diz quem falou, ou -1 se ainda não chegou.
function afterStop(text, span, nextStart, done) {
  if (span.lineEnd >= 0) {
    // Travessão: a marcação fica na própria linha.
    return span.lineEnd < text.length || done ? span.lineEnd : -1
  }
  // Com outra fala adiante, o trecho para antes da aspa que a abre.
  const hasNext = nextStart < text.length
  const limit = Math.min(hasNext ? Math.max(span.end, nextStart - 1) : nextStart, span.end + AFTER_CHARS)
  const chunk = text.slice(span.end, limit)
  let lead = 0
  while (lead < chunk.length && CLOSERS.includes(chunk[lead])) lead += 1
  const found = chunk.slice(lead).search(SENTENCE_END)
  if (found >= 0) return span.end + lead + found + 1
  if (done || hasNext || chunk.length >= AFTER_CHARS) return limit
  return -1
}

export function lineLabel(text, max = LABEL_CHARS) {
  const clean = squash(text)
  if (clean.length <= max) return `“${clean}”`
  const cut = clean.slice(0, max)
  // Corta entre palavras, salvo se o corte já caiu num espaço.
  const space = clean[max] === ' ' ? max : cut.lastIndexOf(' ')
  return `“${(space > max / 2 ? cut.slice(0, space) : cut).replace(/[,;:.\s]+$/, '')}…”`
}

// Falas prontas no texto que já chegou. `done`: o turno acabou e o texto não
// cresce mais. A lista só cresce pelo fim: uma fala pronta não muda de lugar.
// Cada fala: { key, text, label, context } — `context` é o trecho que vai ao
// plano de vozes (do começo do parágrafo até a frase que diz quem falou).
export function spokenLines(text, { done = false } = {}) {
  const source = String(text || '')
  const spans = speechSpans(source)
  const out = []
  for (let index = 0; index < spans.length; index += 1) {
    const span = spans[index]
    const nextStart = index + 1 < spans.length ? spans[index + 1].start : source.length
    const stop = afterStop(source, span, nextStart, done)
    if (stop < 0) break
    const said = squash(source.slice(span.start, span.end))
    if (!hasWord(said)) continue
    const paragraph = source.lastIndexOf('\n', span.start - 1) + 1
    out.push({
      key: `fala:${out.length}:${said}`,
      text: said,
      label: lineLabel(said),
      context: source.slice(paragraph, stop).trim(),
    })
  }
  return out
}

function folded(text) {
  return squash(text).replace(/^["“”«»—–― ]+|["“”«»—–― ]+$/g, '').toLowerCase()
}

// Voz e emoção da fala dentro do plano do trecho dela. A fala é a última do
// trecho: vale o último segmento que a contém; se esse é do narrador (NPC sem
// voz no card), fica com o narrador.
export function lineVoiceFromPlan(lineText, segments) {
  const want = folded(lineText)
  const rows = Array.isArray(segments) ? segments : []
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    if (want && folded(rows[index]?.text).includes(want)) {
      return { voice: rows[index].voice || null, emotion: rows[index].emotion || null }
    }
  }
  return { voice: null, emotion: null }
}

const MAX_AUDIO_BYTES = 24 * 1024 * 1024
const MAX_PLANS = 200

// plan(text, signal) → {segments}; tts(part, signal) → Response de áudio.
// Devolve as mesmas duas chamadas, com memória: cada plano e cada áudio é
// pedido ao servidor uma vez. Pedido cortado ou com erro não fica guardado.
export function createSpeechOnce({ plan, tts, maxBytes = MAX_AUDIO_BYTES } = {}) {
  const plans = new Map()
  const audio = new Map()
  let bytes = 0

  async function planText(text, signal) {
    const key = String(text || '')
    if (plans.has(key)) return plans.get(key)
    const planned = await plan(key, signal)
    const segments = Array.isArray(planned?.segments) ? planned.segments : []
    const value = { segments }
    if (plans.size >= MAX_PLANS) plans.delete(plans.keys().next().value)
    plans.set(key, value)
    return value
  }

  // Plano de uma fala só: um segmento, com a voz de quem a disse.
  async function planLine(line, signal) {
    const planned = await planText(line?.context || line?.text || '', signal)
    const { voice, emotion } = lineVoiceFromPlan(line?.text, planned.segments)
    return { segments: [{ text: String(line?.text || ''), voice, emotion }] }
  }

  function keep(key, buffer) {
    if (audio.has(key) || buffer.byteLength === 0 || buffer.byteLength > maxBytes) return
    audio.set(key, buffer)
    bytes += buffer.byteLength
    // Passou do teto: saem os mais antigos.
    for (const [old, value] of audio) {
      if (bytes <= maxBytes) break
      audio.delete(old)
      bytes -= value.byteLength
    }
  }

  async function ttsOnce(part, signal) {
    const key = JSON.stringify([part?.voice || '', part?.emotion || '', part?.text || ''])
    const hit = audio.get(key)
    if (hit) {
      return new Response(hit.slice(0), { status: 200, headers: { 'content-type': 'audio/wav' } })
    }
    const response = await tts(part, signal)
    if (response?.ok && response.body && typeof response.clone === 'function') {
      // A cópia junta os bytes enquanto o original toca.
      response.clone().arrayBuffer().then((buffer) => keep(key, buffer)).catch(() => {})
    }
    return response
  }

  return {
    planText,
    planLine,
    tts: ttsOnce,
    get audioBytes() {
      return bytes
    },
  }
}
