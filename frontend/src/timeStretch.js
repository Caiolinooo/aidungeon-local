// Muda a velocidade de uma fala PCM16 mono sem mudar o tom (WSOLA).
//
// O servidor de voz não recebe velocidade, então o tocador estica ou encurta
// o áudio aqui, em fluxo: cada pedaço que chega já sai processado. A ideia:
// janelas de 30 ms são lidas da entrada com passo `Hs * velocidade` e somadas
// na saída com passo fixo `Hs` (metade da janela). Para o tom não quebrar na
// emenda, cada janela é procurada ±8 ms em volta do ponto ideal, onde mais se
// parece com a continuação natural da janela anterior.
//
// Sem dependências e sem Web Audio: os testes rodam no node.

export const SPEED_MIN = 0.5
export const SPEED_MAX = 2

export function clampSpeed(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return 1
  return Math.min(SPEED_MAX, Math.max(SPEED_MIN, n))
}

// Velocidade final de uma fala: a preferência de quem ouve vezes a velocidade
// própria da voz (a que o autor deu à voz do mundo). O produto fica na mesma
// faixa de 0,5× a 2×, que é onde o esticador mantém a fala inteligível.
export function combineSpeed(listener, voice = 1) {
  const own = Number(voice)
  const factor = Number.isFinite(own) && own > 0 ? clampSpeed(own) : 1
  return Math.round(clampSpeed(clampSpeed(listener) * factor) * 100) / 100
}

const EMPTY = new Int16Array(0)

function toInt16(floats, length) {
  const out = new Int16Array(length)
  for (let i = 0; i < length; i += 1) {
    const v = Math.round(floats[i])
    out[i] = v > 32767 ? 32767 : v < -32768 ? -32768 : v
  }
  return out
}

// { process(Int16Array) -> Int16Array, flush() -> Int16Array, bypass }
export function createTimeStretcher({ sampleRate = 24000, speed = 1 } = {}) {
  const rate = clampSpeed(speed)
  const bypass = Math.abs(rate - 1) < 0.01
  const half = Math.max(32, Math.round((sampleRate * 0.03) / 2)) // Hs
  const size = half * 2 // janela
  const step = half * rate // Ha
  const reach = Math.max(8, Math.round(sampleRate * 0.008)) // busca ±
  const rise = new Float32Array(half)
  for (let i = 0; i < half; i += 1) rise[i] = 0.5 - 0.5 * Math.cos((Math.PI * (i + 0.5)) / half)

  let buf = new Float32Array(0) // entrada ainda necessária
  let base = 0 // posição absoluta de buf[0]
  let total = 0 // amostras reais recebidas
  let padded = 0 // fim absoluto de buf (com o silêncio do flush)
  let frame = 0
  let prev = 0 // início absoluto da janela anterior
  let tail = new Float32Array(half)
  let done = false

  const append = (samples) => {
    const merged = new Float32Array(buf.length + samples.length)
    merged.set(buf)
    merged.set(samples, buf.length)
    buf = merged
    padded += samples.length
  }

  // Melhor início perto de `ideal`: maior correlação com a continuação natural.
  const align = (ideal) => {
    const ref = prev + half - base
    const lo = Math.max(base, ideal - reach)
    const hi = ideal + reach
    let best = ideal < base ? base : ideal
    let bestScore = -Infinity
    for (let cand = lo; cand <= hi; cand += 1) {
      const at = cand - base
      let dot = 0
      let energy = 1e-3
      for (let i = 0; i < half; i += 2) {
        const a = buf[at + i]
        dot += a * buf[ref + i]
        energy += a * a
      }
      const score = dot / Math.sqrt(energy)
      if (score > bestScore) {
        bestScore = score
        best = cand
      }
    }
    return best
  }

  // Produz as janelas que já cabem; `limit`: só janelas com ponto ideal antes dele.
  const run = (limit) => {
    const chunks = []
    let produced = 0
    for (;;) {
      const ideal = Math.round(frame * step)
      if (ideal >= limit) break
      if (ideal + reach + size > padded) break
      const start = frame === 0 ? 0 : align(ideal)
      const at = start - base
      const out = new Float32Array(half)
      if (frame === 0) {
        for (let i = 0; i < half; i += 1) out[i] = buf[at + i]
      } else {
        for (let i = 0; i < half; i += 1) out[i] = tail[i] + buf[at + i] * rise[i]
      }
      for (let i = 0; i < half; i += 1) tail[i] = buf[at + half + i] * rise[half - 1 - i]
      prev = start
      frame += 1
      chunks.push(out)
      produced += half
      // Solta o que nenhuma janela futura vai ler.
      const keep = Math.max(base, Math.min(prev + half, Math.round(frame * step) - reach))
      if (keep - base > size * 8) {
        buf = buf.slice(keep - base)
        base = keep
      }
    }
    const joined = new Float32Array(produced)
    let offset = 0
    for (const chunk of chunks) {
      joined.set(chunk, offset)
      offset += chunk.length
    }
    return joined
  }

  return {
    bypass,
    process(samples) {
      if (done || !samples?.length) return EMPTY
      if (bypass) return samples
      append(Float32Array.from(samples))
      total += samples.length
      const out = run(Infinity)
      return toInt16(out, out.length)
    },
    // Fim da fala: processa o resto (com silêncio de apoio) e entrega a cauda.
    flush() {
      if (done || bypass) return EMPTY
      done = true
      if (total === 0) return EMPTY
      if (total < size && frame === 0) {
        // Fala mais curta que uma janela: sai como veio.
        return toInt16(buf, total)
      }
      append(new Float32Array(size * 2 + reach + Math.ceil(step)))
      const body = run(total)
      // A cauda é a segunda metade (já em fade) da última janela. Dela só sai
      // o trecho que ainda é fala: o silêncio de apoio não vira som.
      const spoken = Math.min(half, Math.max(0, total - prev - half))
      const out = new Float32Array(body.length + spoken)
      out.set(body)
      out.set(tail.subarray(0, spoken), body.length)
      return toInt16(out, out.length)
    },
  }
}

// Atalho para um áudio inteiro (testes e trechos curtos).
export function stretchPcm16(samples, { sampleRate = 24000, speed = 1 } = {}) {
  const stretcher = createTimeStretcher({ sampleRate, speed })
  const head = stretcher.process(samples)
  const rest = stretcher.flush()
  if (!rest.length) return head
  const out = new Int16Array(head.length + rest.length)
  out.set(head)
  out.set(rest, head.length)
  return out
}
