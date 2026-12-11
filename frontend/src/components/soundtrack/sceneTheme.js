// Tema da trilha pela cena, na tela principal do jogo: combate quando a barra
// mostra inimigos; fora dele, pelo tipo de lugar (environment.place_kind).
// A escolha manual do jogador vence: depois que ele troca a música no painel,
// a cena não mexe mais (até ele pedir "seguir a cena" de novo).
// Regras puras, sem React nem áudio, para os testes do node --test.

const AUTO_PREFIX = 'aidl:trilha-cena:v1:'

// Clima da cena → temas que servem, do melhor para o aceitável. Só entram os
// que existem em soundtrackMusic.js; tema novo de batalha é só pôr o id aqui.
export const MOOD_THEMES = {
  combat: ['batalha', 'combate', 'cripta'],
  danger: ['cripta'],
  calm: ['lareira'],
  travel: ['estrada'],
}

// Tipos de lugar do backend (sim/environment.py) → clima.
const PLACE_MOOD = {
  perigo: 'danger',
  comida_bebida: 'calm',
  moradia: 'calm',
  culto: 'calm',
  trabalho: 'calm',
  comercio: 'calm',
  encontro: 'calm',
  poder: 'calm',
  seguranca: 'danger',
  transporte: 'travel',
  ermo: 'travel',
}

function activeFoes(hud) {
  const foes = Array.isArray(hud?.foes) ? hud.foes : []
  return foes.filter((foe) => {
    if (!foe || typeof foe !== 'object') return false
    const hp = Number(foe.hp)
    return !Number.isFinite(hp) || hp > 0
  }).length
}

// 'combat' | 'danger' | 'calm' | 'travel' | '' (cena sem pista: não muda nada).
export function sceneMood({ hud = null, scene = null } = {}) {
  if (hud?.ended) return ''
  if (activeFoes(hud) > 0) return 'combat'
  const kind = typeof scene?.environment?.place_kind === 'string' ? scene.environment.place_kind : ''
  return PLACE_MOOD[kind] || ''
}

// Id do tema para a cena, entre os que existem. '' = deixa como está.
export function themeForScene(state, themeIds) {
  const mood = sceneMood(state)
  if (!mood) return ''
  const known = new Set(Array.isArray(themeIds) ? themeIds : [])
  return (MOOD_THEMES[mood] || []).find((id) => known.has(id)) || ''
}

export function normalizeAuto(raw) {
  const value = raw && typeof raw === 'object' ? raw : {}
  return {
    applied: typeof value.applied === 'string' ? value.applied : '',
    manual: value.manual === true,
  }
}

// O que fazer com a preferência guardada quando a cena pede `desired`.
//   prefs      — preferência atual da campanha ({ theme, ... })
//   auto       — marca deste arquivo ({ applied, manual })
// Devolve { auto, theme }: a marca nova e o tema a gravar ('' = não gravar).
export function resolveSceneTheme({ prefs, auto, desired, defaultTheme = '' }) {
  const mark = normalizeAuto(auto)
  const current = typeof prefs?.theme === 'string' ? prefs.theme : ''
  if (mark.manual) return { auto: mark, theme: '' }
  // O painel mudou o tema depois da última escolha automática: é do jogador.
  if (mark.applied && current !== mark.applied) {
    return { auto: { applied: mark.applied, manual: true }, theme: '' }
  }
  // Nunca houve escolha automática e o tema já não é o padrão: veio do jogador.
  if (!mark.applied && current && current !== defaultTheme) {
    return { auto: { applied: '', manual: true }, theme: '' }
  }
  if (!desired) return { auto: mark, theme: '' }
  if (desired === current) return { auto: { applied: desired, manual: false }, theme: '' }
  return { auto: { applied: desired, manual: false }, theme: desired }
}

function defaultStorage() {
  try {
    return globalThis.localStorage || null
  } catch {
    return null
  }
}

function autoKey(campaignId) {
  return `${AUTO_PREFIX}${String(campaignId || '').trim() || 'sem-campanha'}`
}

export function loadAuto(campaignId, storage = defaultStorage()) {
  try {
    const raw = storage?.getItem(autoKey(campaignId))
    return normalizeAuto(raw ? JSON.parse(raw) : null)
  } catch {
    return normalizeAuto(null)
  }
}

export function saveAuto(campaignId, auto, storage = defaultStorage()) {
  try {
    storage?.setItem(autoKey(campaignId), JSON.stringify(normalizeAuto(auto)))
    return true
  } catch {
    return false
  }
}
