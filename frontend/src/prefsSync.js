// Preferências entre aparelhos: o servidor guarda por conta; o localStorage
// continua sendo a cópia para abrir sem rede. Puro, sem fetch.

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
