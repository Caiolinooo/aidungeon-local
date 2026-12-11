// Trilha offline: temas originais compostos aqui mesmo, por regra.
//
// Nada vem de rede nem de arquivo de terceiros. Cada tema é uma receita
// (tom, escala, andamento, progressão, padrão de arpejo) e um gerador com
// semente fixa escreve as notas. renderTheme() sintetiza o laço inteiro em
// JavaScript puro (pad senoidal, baixo, corda dedilhada Karplus-Strong, sino),
// então o mesmo código toca no navegador e é medido nos testes em Node.
//
// O laço é contínuo: caudas de notas e ecos que passam do fim voltam para o
// começo do buffer (índice módulo N), e o buffer toca com loop=true.

export const SAMPLE_RATE = 22050
const BEATS_PER_BAR = 4

// Graus em semitons a partir da tônica.
const SCALES = {
  dorian: [0, 2, 3, 5, 7, 9, 10],
  major: [0, 2, 4, 5, 7, 9, 11],
  aeolian: [0, 2, 3, 5, 7, 8, 10],
}

export const THEMES = [
  {
    id: 'lareira',
    title: 'Lareira da estalagem',
    mood: 'Calmo, cordas dedilhadas',
    root: 50, // D3
    scale: 'dorian',
    bpm: 84,
    bars: 8,
    progression: [0, 3, 0, 6, 0, 3, 4, 0], // i IV i VII i IV v i
    arp: [0, 2, 1, 2, 0, 2, 1, 3],
    restChance: 0.12,
    bellChance: 0.18,
    padLevel: 0.11,
    pluckLevel: 0.34,
    bassLevel: 0.22,
    bellLevel: 0.07,
    echo: 0.28,
    seed: 1307,
  },
  {
    id: 'estrada',
    title: 'Estrada ao amanhecer',
    mood: 'Leve, de viagem',
    root: 55, // G3
    scale: 'major',
    bpm: 98,
    bars: 8,
    progression: [0, 3, 5, 4, 0, 2, 3, 4], // I IV vi V I iii IV V
    arp: [0, 1, 2, 1, 3, 1, 2, 1],
    restChance: 0.08,
    bellChance: 0.24,
    padLevel: 0.09,
    pluckLevel: 0.32,
    bassLevel: 0.24,
    bellLevel: 0.08,
    echo: 0.22,
    seed: 2203,
  },
  {
    id: 'cripta',
    title: 'Cripta silenciosa',
    mood: 'Tenso, esparso',
    root: 45, // A2
    scale: 'aeolian',
    bpm: 60,
    bars: 8,
    progression: [0, 5, 3, 4, 0, 5, 1, 4], // i VI iv v i VI ii° v
    arp: [0, 2, 4, 2, 1, 4, 2, 4],
    restChance: 0.45,
    bellChance: 0.3,
    padLevel: 0.15,
    pluckLevel: 0.22,
    bassLevel: 0.26,
    bellLevel: 0.09,
    echo: 0.4,
    seed: 4111,
  },
]

export const DEFAULT_THEME = THEMES[0].id

export function themeById(id) {
  return THEMES.find((theme) => theme.id === id) || null
}

export function midiToHz(midi) {
  return 440 * 2 ** ((midi - 69) / 12)
}

// PRNG pequeno e determinístico (mulberry32).
export function seededRandom(seed) {
  let state = seed >>> 0
  return () => {
    state = (state + 0x6d2b79f5) >>> 0
    let t = state
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

// Nota midi do grau `degree` (pode passar de 7: sobe oitavas).
function degreeMidi(theme, degree) {
  const scale = SCALES[theme.scale] || SCALES.major
  const octave = Math.floor(degree / scale.length)
  const step = ((degree % scale.length) + scale.length) % scale.length
  return theme.root + 12 * octave + scale[step]
}

// Tríade do acorde do compasso, em graus da escala.
function chordDegrees(chordRoot) {
  return [chordRoot, chordRoot + 2, chordRoot + 4, chordRoot + 7]
}

// Partitura do laço: lista de notas { voice, start (s), dur (s), midi, vel }.
// Pura e determinística: mesma receita, mesmas notas.
export function composeTheme(theme) {
  const rand = seededRandom(theme.seed)
  const beat = 60 / theme.bpm
  const bar = beat * BEATS_PER_BAR
  const notes = []
  for (let b = 0; b < theme.bars; b += 1) {
    const chordRoot = theme.progression[b % theme.progression.length]
    const chord = chordDegrees(chordRoot)
    const t0 = b * bar
    // Pad: três vozes do acorde, uma oitava acima, segurando o compasso.
    for (const degree of chord.slice(0, 3)) {
      notes.push({ voice: 'pad', start: t0, dur: bar * 1.05, midi: degreeMidi(theme, degree + 7), vel: 1 })
    }
    // Baixo: tônica do acorde nos tempos 1 e 3.
    notes.push({ voice: 'bass', start: t0, dur: beat * 1.8, midi: degreeMidi(theme, chordRoot) - 12, vel: 1 })
    notes.push({ voice: 'bass', start: t0 + beat * 2, dur: beat * 1.6, midi: degreeMidi(theme, chordRoot) - 12, vel: 0.8 })
    // Arpejo em colcheias, com pausas e vizinhas da escala sorteadas.
    for (let i = 0; i < BEATS_PER_BAR * 2; i += 1) {
      if (i > 0 && rand() < theme.restChance) continue
      let degree = chord[theme.arp[i % theme.arp.length] % chord.length] + 7
      if (rand() < 0.15) degree += rand() < 0.5 ? 1 : -1
      const accent = i % 2 === 0 ? 1 : 0.72
      notes.push({ voice: 'pluck', start: t0 + i * beat / 2, dur: beat * 1.6, midi: degreeMidi(theme, degree), vel: accent * (0.85 + rand() * 0.15) })
    }
    // Sino: frase alta e rara, no tempo 2 ou 4.
    if (rand() < theme.bellChance * 2) {
      const at = rand() < 0.5 ? 1 : 3
      const degree = chord[Math.floor(rand() * 3)] + 14
      notes.push({ voice: 'bell', start: t0 + at * beat, dur: beat * 3, midi: degreeMidi(theme, degree), vel: 0.8 + rand() * 0.2 })
    }
  }
  return { notes, seconds: bar * theme.bars, beat }
}

function addWrapped(out, index, value) {
  const n = out.length
  out[((index % n) + n) % n] += value
}

function renderPad(out, note, level, sr) {
  const f = midiToHz(note.midi)
  const start = Math.round(note.start * sr)
  const len = Math.round(note.dur * sr)
  const attack = Math.min(len * 0.35, sr * 1.2)
  const release = Math.min(len * 0.4, sr * 1.4)
  const w1 = 2 * Math.PI * f / sr
  const w2 = 2 * Math.PI * f * 1.004 / sr
  for (let i = 0; i < len; i += 1) {
    let env = 1
    if (i < attack) env = i / attack
    else if (i > len - release) env = (len - i) / release
    const s = Math.sin(w1 * i) + 0.6 * Math.sin(w2 * i) + 0.12 * Math.sin(2 * w1 * i)
    addWrapped(out, start + i, s * env * level * note.vel * 0.55)
  }
}

function renderBass(out, note, level, sr) {
  const f = midiToHz(note.midi)
  const start = Math.round(note.start * sr)
  const len = Math.round(note.dur * sr)
  const w = 2 * Math.PI * f / sr
  const attack = sr * 0.012
  for (let i = 0; i < len; i += 1) {
    const env = Math.min(1, i / attack) * Math.exp(-i / (sr * 0.9)) * Math.min(1, (len - i) / (sr * 0.05))
    const s = Math.sin(w * i) + 0.25 * Math.sin(2 * w * i)
    addWrapped(out, start + i, s * env * level * note.vel)
  }
}

// Karplus-Strong: ruído curto filtrado num laço que perde energia.
function renderPluck(out, note, level, sr, rand) {
  const f = midiToHz(note.midi)
  const period = Math.max(2, Math.round(sr / f))
  const ring = new Float32Array(period)
  for (let i = 0; i < period; i += 1) ring[i] = rand() * 2 - 1
  const start = Math.round(note.start * sr)
  const len = Math.round(note.dur * sr)
  const decay = 0.994
  let prev = 0
  let pos = 0
  for (let i = 0; i < len; i += 1) {
    const cur = ring[pos]
    const next = ring[(pos + 1) % period]
    ring[pos] = decay * 0.5 * (cur + next)
    pos = (pos + 1) % period
    // Passa-baixas de um polo: tira o chiado do ataque.
    prev += 0.5 * (cur - prev)
    const fade = Math.min(1, (len - i) / (sr * 0.08))
    addWrapped(out, start + i, prev * fade * level * note.vel)
  }
}

function renderBell(out, note, level, sr) {
  const f = midiToHz(note.midi)
  const start = Math.round(note.start * sr)
  const len = Math.round(note.dur * sr)
  const w = 2 * Math.PI * f / sr
  for (let i = 0; i < len; i += 1) {
    const env = Math.min(1, i / (sr * 0.004)) * Math.exp(-i / (sr * 0.7)) * Math.min(1, (len - i) / (sr * 0.05))
    const s = Math.sin(w * i) + 0.35 * Math.sin(2.76 * w * i) * Math.exp(-i / (sr * 0.2))
    addWrapped(out, start + i, s * env * level * note.vel)
  }
}

// Sintetiza o laço do tema: Float32Array mono em `sampleRate`, pico ≤ 0,8.
export function renderTheme(themeOrId, { sampleRate = SAMPLE_RATE } = {}) {
  const theme = typeof themeOrId === 'string' ? themeById(themeOrId) : themeOrId
  if (!theme) throw new Error(`tema desconhecido: ${themeOrId}`)
  const { notes, seconds, beat } = composeTheme(theme)
  const sr = sampleRate
  const out = new Float32Array(Math.round(seconds * sr))
  const rand = seededRandom(theme.seed ^ 0x5eed)
  for (const note of notes) {
    if (note.voice === 'pad') renderPad(out, note, theme.padLevel, sr)
    else if (note.voice === 'bass') renderBass(out, note, theme.bassLevel, sr)
    else if (note.voice === 'pluck') renderPluck(out, note, theme.pluckLevel, sr, rand)
    else if (note.voice === 'bell') renderBell(out, note, theme.bellLevel, sr)
  }
  // Eco em colcheia pontuada, circular: o eco do fim cai no começo.
  if (theme.echo > 0) {
    const delay = Math.round(beat * 0.75 * sr)
    const dry = Float32Array.from(out)
    const wet = new Float32Array(out.length)
    for (let pass = 0; pass < 2; pass += 1) {
      for (let i = 0; i < out.length; i += 1) {
        const from = (i - delay + out.length) % out.length
        wet[i] = dry[from] + wet[from] * theme.echo
      }
    }
    for (let i = 0; i < out.length; i += 1) out[i] = dry[i] + wet[i] * theme.echo
  }
  // Limitador suave e normalização.
  let peak = 0
  for (let i = 0; i < out.length; i += 1) {
    out[i] = Math.tanh(out[i] * 1.2)
    const a = Math.abs(out[i])
    if (a > peak) peak = a
  }
  if (peak > 0) {
    const gain = 0.8 / peak
    for (let i = 0; i < out.length; i += 1) out[i] *= gain
  }
  return { samples: out, sampleRate: sr, seconds }
}

// Medidas usadas pelos testes e pelo indicador "tem som".
export function signalStats(samples) {
  let sum = 0
  let peak = 0
  let bad = 0
  for (let i = 0; i < samples.length; i += 1) {
    const v = samples[i]
    if (!Number.isFinite(v)) {
      bad += 1
      continue
    }
    sum += v * v
    const a = Math.abs(v)
    if (a > peak) peak = a
  }
  return { rms: Math.sqrt(sum / Math.max(1, samples.length)), peak, bad }
}
