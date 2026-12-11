// Preferências entre aparelhos: o servidor guarda por conta; o localStorage
// continua sendo a cópia para abrir sem rede. Puro, sem fetch.

// Chaves do localStorage (tema e leitura: themeContext.jsx; voz: voiceOutput.js).
export const THEME_KEY = 'aidl_theme'
export const PREFS_KEY = 'aidl_reader_prefs'
export const VOICE_KEY = 'aidl:voice-output'
export const THEMES = ['obsidian', 'parchment', 'oled']

export function toServerPrefs(theme, readerPrefs) {
  const out = {}
  if (theme) out.theme = theme
  if (readerPrefs && typeof readerPrefs === 'object') out.reader = { ...readerPrefs }
  return out
}

export function samePrefs(a, b) {
  return stable(a) === stable(b)
}

function stable(value) {
  if (!value || typeof value !== 'object') return JSON.stringify(value ?? null)
  if (Array.isArray(value)) return `[${value.map(stable).join(',')}]`
  return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stable(value[key])}`).join(',')}}`
}

// Ao entrar: o que a conta já tem no servidor vence o aparelho; o que a
// conta ainda não tem fica como está aqui (e sobe em seguida).
export function hydrate(local, remote) {
  const theme = remote?.theme || local.theme
  const reader = { ...(local.reader || {}), ...(remote?.reader || {}) }
  const merged = { theme, reader }
  return {
    ...merged,
    changedLocal: !samePrefs(merged, { theme: local.theme, reader: local.reader || {} }),
    // Servidor sem nada, ou com menos do que o aparelho: manda o conjunto.
    needsPush: !samePrefs(toServerPrefs(theme, reader), {
      ...(remote?.theme ? { theme: remote.theme } : {}),
      ...(remote?.reader ? { reader: remote.reader } : {}),
    }),
  }
}

// Evento `storage` (outra aba deste navegador mexeu no localStorage) → o que
// esta aba faz. `null`: nada. Quem gravou já manda ao servidor; aqui é só
// aplicar na tela, sem rede e sem esperar relógio.
export function storageChange(event, local, tokenKey = 'aidl_token') {
  const key = event?.key ?? null
  // key null = localStorage.clear(): a sessão pode ter ido junto.
  if (key === null || key === tokenKey) return { kind: 'session' }
  if (key === THEME_KEY) {
    const theme = event.newValue
    return THEMES.includes(theme) && theme !== local?.theme ? { kind: 'theme', theme } : null
  }
  if (key === PREFS_KEY) {
    const reader = parseObject(event.newValue)
    if (!reader) return null
    const merged = { ...(local?.reader || {}), ...reader }
    // Mesmo conteúdo (a ordem das chaves pode mudar de aba para aba): parar
    // aqui é o que impede duas abas de ficarem se respondendo.
    return samePrefs(merged, local?.reader || {}) ? null : { kind: 'reader', reader: merged }
  }
  if (key === VOICE_KEY) {
    const voice = parseObject(event.newValue)
    return voice ? { kind: 'voice', voice } : null
  }
  return null
}

function parseObject(raw) {
  try {
    const value = JSON.parse(raw)
    return value && typeof value === 'object' && !Array.isArray(value) ? value : null
  } catch {
    return null
  }
}

// Reler do servidor ao voltar para a aba (outro aparelho pode ter mudado
// algo): só com sessão, sem mudança local esperando subir, com a aba à vista
// e não mais que uma vez a cada `gapMs`.
export function shouldPull({ session, pending, hidden, now, lastPull, gapMs = 15000 }) {
  if (!session || pending || hidden) return false
  return Number(now) - Number(lastPull || 0) >= gapMs
}

// Resposta de uma releitura: o que mudou em outro aparelho vence o que está
// na tela. Carimbo igual ao da última leitura = nada a fazer.
export function applyRemote(local, remote, lastStamp) {
  const stamp = remote?.updated_at || null
  if (!stamp || stamp === lastStamp) return { changed: false, stamp: lastStamp ?? stamp }
  const next = hydrate(local, remote?.prefs || {})
  return { changed: next.changedLocal, stamp, theme: next.theme, reader: next.reader }
}
