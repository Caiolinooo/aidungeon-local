// Escolha da música a partir da cena e da biblioteca do servidor. Só lógica,
// sem React nem Web Audio: testada em frontend/tests/soundtrackAuto.test.js.

import { DEFAULT_THEME, themeById } from './soundtrackMusic.js'
import { AUTO_THEME, FILE_THEME, trackIdOf } from './soundtrackStore.js'

export const USES = [
  { id: 'exploracao', label: 'Exploração' },
  { id: 'combate', label: 'Combate' },
  { id: 'cidade', label: 'Cidade' },
  { id: 'tensao', label: 'Tensão' },
  { id: 'criacao', label: 'Criação de personagem' },
]
export const PLACE_PREFIX = 'local:'

// Sem faixa enviada para o uso, um tema embutido cobre a cena.
export const USE_THEMES = {
  exploracao: 'estrada',
  combate: 'cripta',
  cidade: 'lareira',
  tensao: 'cripta',
  criacao: 'lareira',
}

export function themeForUse(use) {
  return USE_THEMES[use] || DEFAULT_THEME
}

export function useLabel(use) {
  const text = String(use || '')
  if (!text) return 'Sem uso'
  if (text.startsWith(PLACE_PREFIX)) return `Lugar: ${text.slice(PLACE_PREFIX.length)}`
  return USES.find((row) => row.id === text)?.label || text
}

export function placeUse(place) {
  const name = String(place || '').replace(/\s+/g, ' ').trim()
  return name ? `${PLACE_PREFIX}${name}` : ''
}

// Valor do seletor de uso: '' | um uso fixo | 'local' (pede o nome do lugar).
export function useSelectValue(use) {
  const text = String(use || '')
  return text.startsWith(PLACE_PREFIX) ? 'local' : text
}

function findTrack(tracks, id) {
  return (tracks || []).find((track) => track.id === id) || null
}

/**
 * O que deve tocar. Devolve { kind: 'theme' | 'track' | 'file', id, title, why }.
 *
 * - prefs.theme 'auto': faixa que o servidor escolheu para a cena; sem faixa,
 *   o tema embutido que o mundo declarou; depois `sceneTheme` (quem monta o
 *   controle pode escolher o tema pela cena); por fim o tema do uso.
 * - 'faixa:<id>': a faixa, se ainda existe.
 * - 'arquivo': o arquivo do jogador, se ainda está guardado.
 * - senão, o tema embutido escolhido.
 */
export function chooseSource({ prefs, now = null, tracks = [], file = null, sceneTheme = '' } = {}) {
  const theme = prefs?.theme
  const builtin = (id, why) => {
    const found = themeById(id) || themeById(DEFAULT_THEME)
    return { kind: 'theme', id: found.id, title: found.title, why }
  }
  if (theme === AUTO_THEME) {
    if (now?.track?.id) return { kind: 'track', id: now.track.id, title: now.track.name, why: now.reason || '' }
    if (now?.theme && themeById(now.theme)) return builtin(now.theme, now.reason || 'padrao')
    if (sceneTheme && themeById(sceneTheme)) return builtin(sceneTheme, 'cena')
    return builtin(themeForUse(now?.use), now?.use || '')
  }
  const trackId = trackIdOf(theme)
  if (trackId) {
    const track = findTrack(tracks, trackId)
    return track ? { kind: 'track', id: track.id, title: track.name, why: 'escolha' } : builtin(DEFAULT_THEME, 'sumiu')
  }
  if (theme === FILE_THEME) {
    return file?.blob ? { kind: 'file', id: 'arquivo', title: file.name, why: 'escolha' } : builtin(DEFAULT_THEME, 'sumiu')
  }
  return builtin(theme, 'escolha')
}

// Mesma chave = mesma música: não reinicia o que já toca.
export function sourceKey(source) {
  return source ? `${source.kind}:${source.id}` : ''
}

const WHY = {
  gatilho: 'pedida pela história',
  combate: 'combate',
  local: 'este lugar',
  criacao: 'criação de personagem',
  tensao: 'tensão',
  cidade: 'cidade',
  exploracao: 'exploração',
  padrao: 'padrão do mundo',
  cena: 'a cena',
}

export function sourceLine(source, { auto = false } = {}) {
  if (!source) return ''
  const reason = auto && WHY[source.why] ? ` (${WHY[source.why]})` : ''
  return `${source.title}${reason}`
}

// Aviso de música vindo do turno (payload.music): { track } fixa, { clear } solta.
// Devolve o `now` otimista até a próxima leitura do servidor.
export function applyTurnMusic(now, music, tracks = []) {
  if (!music || typeof music !== 'object') return now
  if (music.clear) return now
  const wanted = String(music.track || '').trim().toLowerCase()
  const track = (tracks || []).find((row) => row.id === music.track || row.name.trim().toLowerCase() === wanted)
  if (track) return { ...(now || {}), track, theme: null, reason: 'gatilho' }
  if (themeById(wanted)) return { ...(now || {}), track: null, theme: wanted, reason: 'gatilho' }
  return now
}

export function formatDuration(seconds) {
  const total = Math.round(Number(seconds) || 0)
  if (total <= 0) return ''
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

// Faixas em ordem de leitura: as que têm uso primeiro (na ordem dos usos),
// depois as de lugar por nome, depois as guardadas sem uso.
export function sortTracks(tracks) {
  const rank = (track) => {
    const index = USES.findIndex((row) => row.id === track.use)
    if (index >= 0) return index
    return String(track.use || '').startsWith(PLACE_PREFIX) ? USES.length : USES.length + 1
  }
  return [...(tracks || [])].sort((a, b) => rank(a) - rank(b)
    || String(a.use).localeCompare(String(b.use), 'pt-BR')
    || String(a.name).localeCompare(String(b.name), 'pt-BR'))
}

export function generationHelp(enabled) {
  return enabled
    ? 'Descreva a música e dê um nome à tomada. Ela aparece na lista quando ficar pronta.'
    : 'Este servidor não tem modelo de música ligado. Envie um arquivo de áudio (mp3, ogg, wav, m4a, flac) e escolha quando ele toca.'
}
