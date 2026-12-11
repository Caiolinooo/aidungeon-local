import { useEffect, useState } from 'react'

import { createApiKey, listApiKeys, revokeApiKey } from '../api/studio.js'
import { keyRows } from './studioExtras.js'

const BTN = 'rounded-lg border border-subtle px-3 py-1.5 text-xs font-semibold text-secondary hover:border-accent-pri disabled:opacity-40'

/**
 * Chaves de API para ferramentas de autor (scripts, editores externos). Cada
 * chave vale como a sua conta, mas só nas rotas de cenário, mundo e mods.
 */
export default function ApiKeysPanel() {
  const [keys, setKeys] = useState([])
  const [label, setLabel] = useState('')
  const [fresh, setFresh] = useState(null)
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    listApiKeys().then((data) => setKeys(data.keys || [])).catch((err) => setError(err.message))
  }, [])

  const run = async (fn) => {
    setBusy(true)
    setError('')
    try {
      await fn()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const create = (event) => {
    event.preventDefault()
    run(async () => {
      const created = await createApiKey(label.trim())
      setFresh(created)
      setCopied(false)
      setLabel('')
      setKeys((await listApiKeys()).keys || [])
    })
  }

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(fresh.key)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  const rows = keyRows(keys)
  return (
    <section className="mt-6 rounded-2xl border border-subtle bg-surface p-4" aria-labelledby="api-keys-title" data-testid="api-keys">
      <h3 id="api-keys-title" className="text-xs font-semibold uppercase tracking-wider text-muted">Chaves de API de autor</h3>
      <p className="mt-2 text-xs text-secondary">
        Para scripts e editores externos. A chave vale como a sua conta, mas só para cenários, mundos e mods: não joga nem lê partidas.
      </p>
      <form onSubmit={create} className="mt-3 flex flex-wrap items-end gap-2">
        <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-secondary">
          Nome da chave
          <input
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            maxLength={60}
            placeholder="Ex.: editor no notebook"
            className="w-full min-w-0 rounded-lg border border-subtle bg-canvas px-3 py-2 text-sm text-primary outline-none focus:border-accent-pri"
          />
        </label>
        <button type="submit" disabled={busy} className={BTN}>Criar chave</button>
      </form>
      {error && <p role="alert" className="mt-2 break-words text-xs text-red-400">{error}</p>}
      {fresh && (
        <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs">
          <p className="font-semibold text-primary">Copie agora. Esta chave não aparece de novo.</p>
          <code className="mt-2 block select-all break-all rounded bg-canvas p-2 text-primary" data-testid="api-key-value">{fresh.key}</code>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <button type="button" className={BTN} onClick={copy}>{copied ? 'Copiada' : 'Copiar'}</button>
            <button type="button" className={BTN} onClick={() => setFresh(null)}>Já guardei</button>
          </div>
          <p className="mt-2 text-secondary">Uso: envie o cabeçalho <code>Authorization: Bearer {'<chave>'}</code>.</p>
        </div>
      )}
      {rows.length > 0 && (
        <ul className="mt-3 flex flex-col gap-2">
          {rows.map((row) => (
            <li key={row.id} className="flex items-start justify-between gap-2 rounded-lg bg-elevated p-2">
              <div className="min-w-0">
                <div className={`break-words text-sm ${row.active ? 'text-primary' : 'text-muted line-through'}`}>{row.title}</div>
                <div className="break-words text-xs text-muted">{row.detail}</div>
              </div>
              {row.active && (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`Revogar ${row.title}`}
                  className="shrink-0 rounded-lg border border-red-500/40 px-2 py-1 text-xs font-semibold text-red-300 hover:border-red-400 disabled:opacity-40"
                  onClick={() => run(async () => setKeys((await revokeApiKey(row.id)).keys || []))}
                >
                  Revogar
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {rows.length === 0 && !error && <p className="mt-3 text-xs text-muted">Nenhuma chave criada.</p>}
    </section>
  )
}
