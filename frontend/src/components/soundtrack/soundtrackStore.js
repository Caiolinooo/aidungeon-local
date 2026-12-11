// Preferência da trilha por campanha e arquivo de música do jogador.
//
// Fica só neste navegador: localStorage para a preferência, IndexedDB para o
// arquivo. Nada vai para o servidor, para o save, para o pacote .aidl.zip nem
// para outros jogadores da mesa — a aventura salva continua idêntica.

import { DEFAULT_THEME, themeById } from './soundtrackMusic.js'

export const FILE_THEME = 'arquivo'
// Segue a cena: combate, lugar e criação de personagem escolhem a música.
export const AUTO_THEME = 'auto'
// Faixa guardada no servidor (da campanha ou do mundo): 'faixa:<id>'.
export const TRACK_PREFIX = 'faixa:'

export function trackTheme(trackId) {
  return `${TRACK_PREFIX}${trackId}`
}

export function trackIdOf(theme) {
  const text = String(theme || '')
  return text.startsWith(TRACK_PREFIX) ? text.slice(TRACK_PREFIX.length) : ''
}
export const MAX_FILE_BYTES = 40 * 1024 * 1024
const PREFS_PREFIX = 'aidl:trilha:v1:'
const DB_NAME = 'aidl-trilha'
const STORE = 'arquivos'
const AUDIO_EXT = /\.(mp3|ogg|oga|opus|wav|m4a|aac|flac|webm)$/i

// Silêncio até o jogador ligar.
export const DEFAULT_PREFS = Object.freeze({ enabled: false, volume: 0.5, theme: DEFAULT_THEME })

export function normalizePrefs(raw) {
  const value = raw && typeof raw === 'object' ? raw : {}
  const volume = Number(value.volume)
  const known = value.theme === FILE_THEME || value.theme === AUTO_THEME
    || /^faixa:[A-Za-z0-9_-]{1,64}$/.test(String(value.theme || '')) || themeById(value.theme)
  const theme = known ? value.theme : DEFAULT_PREFS.theme
  return {
    enabled: value.enabled === true,
    volume: Number.isFinite(volume) ? Math.min(1, Math.max(0, volume)) : DEFAULT_PREFS.volume,
    theme,
  }
}

function prefsKey(campaignId) {
  return `${PREFS_PREFIX}${String(campaignId || '').trim() || 'sem-campanha'}`
}

function defaultStorage() {
  try {
    return globalThis.localStorage || null
  } catch {
    return null
  }
}

export function loadPrefs(campaignId, storage = defaultStorage()) {
  try {
    const raw = storage?.getItem(prefsKey(campaignId))
    return normalizePrefs(raw ? JSON.parse(raw) : null)
  } catch {
    return { ...DEFAULT_PREFS }
  }
}

// true quando o jogador já escolheu algo nesta campanha.
export function hasPrefs(campaignId, storage = defaultStorage()) {
  try {
    return storage?.getItem(prefsKey(campaignId)) != null
  } catch {
    return false
  }
}

export function savePrefs(campaignId, prefs, storage = defaultStorage()) {
  try {
    storage?.setItem(prefsKey(campaignId), JSON.stringify(normalizePrefs(prefs)))
    return true
  } catch {
    return false
  }
}

// null se o arquivo serve; senão o motivo em português.
export function fileProblem(file) {
  if (!file) return 'Nenhum arquivo escolhido.'
  const type = String(file.type || '')
  const name = String(file.name || '')
  if (!type.startsWith('audio/') && !AUDIO_EXT.test(name)) {
    return 'Esse arquivo não parece ser de áudio (mp3, ogg, wav, m4a, flac…).'
  }
  if (!(file.size > 0)) return 'O arquivo está vazio.'
  if (file.size > MAX_FILE_BYTES) {
    return `Arquivo grande demais (${formatBytes(file.size)}); o limite é ${formatBytes(MAX_FILE_BYTES)}.`
  }
  return null
}

export function formatBytes(bytes) {
  const n = Number(bytes) || 0
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`
  return `${Math.max(1, Math.round(n / 1024))} KB`
}

function openDb(indexedDB) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1)
    request.onupgradeneeded = () => request.result.createObjectStore(STORE)
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
    request.onblocked = () => reject(new Error('IndexedDB bloqueado'))
  })
}

async function withStore(mode, run, indexedDB = globalThis.indexedDB) {
  if (!indexedDB) throw new Error('IndexedDB indisponível')
  const db = await openDb(indexedDB)
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode)
      const request = run(tx.objectStore(STORE))
      tx.oncomplete = () => resolve(request?.result)
      tx.onerror = () => reject(tx.error)
      tx.onabort = () => reject(tx.error || new Error('transação abortada'))
    })
  } finally {
    db.close()
  }
}

// Guarda o arquivo da campanha. Devolve { name, size, type, blob, persisted }:
// persisted=false quando o navegador não deixa guardar (aba anônima, cota) —
// aí o arquivo vale só até fechar a cena.
export async function saveFile(campaignId, file, { indexedDB } = {}) {
  const record = { name: String(file.name || 'música'), size: file.size, type: file.type || '', blob: file }
  try {
    await withStore('readwrite', (store) => store.put(record, String(campaignId)), indexedDB)
    return { ...record, persisted: true }
  } catch {
    return { ...record, persisted: false }
  }
}

export async function loadFile(campaignId, { indexedDB } = {}) {
  try {
    const record = await withStore('readonly', (store) => store.get(String(campaignId)), indexedDB)
    if (!record?.blob) return null
    return { ...record, persisted: true }
  } catch {
    return null
  }
}

export async function removeFile(campaignId, { indexedDB } = {}) {
  try {
    await withStore('readwrite', (store) => store.delete(String(campaignId)), indexedDB)
    return true
  } catch {
    return false
  }
}
