import { useEffect, useState } from 'react'

import { getVoyageKey, saveVoyageKey } from '../api/mods.js'

// Chave do Voyage Studio, salva uma vez por usuário. O servidor nunca a devolve:
// a tela só sabe se existe e os quatro últimos caracteres.
export default function VoyageKey({ onChange }) {
  const [state, setState] = useState(null)
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function took(next) {
    setState(next)
    onChange?.(next)
  }

  useEffect(() => {
    getVoyageKey().then(took).catch(() => took({ saved: false, masked: null }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function save(key) {
    setBusy(true)
    setError('')
    try {
      took(await saveVoyageKey(key))
      setValue('')
      setEditing(false)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  if (!state) return null
  const linkCls = 'text-emerald-400 hover:underline disabled:opacity-50'
  return (
    <div data-testid="voyage-key" className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-3 text-sm">
      {state.saved && !editing ? (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-zinc-300">
          <span>Chave do Voyage Studio salva <span className="text-zinc-500">({state.masked})</span></span>
          <button className={linkCls} disabled={busy} onClick={() => setEditing(true)}>Trocar</button>
          <button className={linkCls} disabled={busy} onClick={() => save('')}>Apagar</button>
        </p>
      ) : (
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => { event.preventDefault(); save(value.trim()) }}
        >
          <label htmlFor="voyage-key-input" className="text-zinc-300">Chave do Voyage Studio</label>
          <input
            id="voyage-key-input"
            type="password"
            autoComplete="off"
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder="sk-voyage-v1-…"
            className="min-w-0 flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-zinc-100"
          />
          <button
            disabled={busy || !value.trim()}
            className="rounded-lg bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            Salvar
          </button>
          {state.saved && (
            <button type="button" className={linkCls} onClick={() => { setEditing(false); setValue('') }}>
              Cancelar
            </button>
          )}
          <p className="w-full text-xs text-zinc-500">
            Com a chave, o jogo lê pela API oficial do Voyage os seus mundos e o conteúdo real dos mods
            publicados. Ela fica salva só na sua conta daqui.
          </p>
        </form>
      )}
      {error && <p role="alert" className="mt-1 text-red-400">{error}</p>}
    </div>
  )
}
