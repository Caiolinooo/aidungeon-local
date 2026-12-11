import { useState } from 'react'
import { ChevronDown, RotateCcw, Search, Trash2 } from 'lucide-react'

import { purgeAdventure, restoreAdventure } from '../api/home.js'
import { filterTrash, purgeLabel } from '../pages/homeEntry.js'
import { fmtDate } from '../utils.js'
import { useToast } from './Toast.jsx'

const focusRing =
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-pri'

// Lixeira da Home: aventuras apagadas ficam 30 dias; dá para buscar, restaurar
// ou apagar de vez (dois cliques). items = GET /api/adventures?trash=1.
export default function HomeTrash({ items, onChanged }) {
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [confirming, setConfirming] = useState('')
  const [busy, setBusy] = useState('')
  if (!items?.length) return null
  const shown = filterTrash(items, query)

  const restore = async (item) => {
    setBusy(item.id)
    try {
      await restoreAdventure(item.id)
      toast(`“${item.title}” voltou para as suas aventuras.`, 'success')
      await onChanged?.()
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy('')
    }
  }

  const purge = async (item) => {
    setBusy(item.id)
    try {
      await purgeAdventure(item.id)
      setConfirming('')
      toast(`“${item.title}” foi apagada de vez.`, 'success')
      await onChanged?.()
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy('')
    }
  }

  return (
    <section aria-labelledby="home-trash" className="rounded-2xl border border-subtle bg-surface/60">
      <h2 id="home-trash">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
          className={`flex min-h-12 w-full items-center justify-between gap-3 rounded-2xl px-4 text-left text-sm font-semibold text-secondary hover:text-primary ${focusRing}`}
        >
          <span className="flex items-center gap-2">
            <Trash2 className="h-4 w-4 text-muted" aria-hidden="true" />
            Lixeira
            <span className="rounded-full bg-elevated px-2 py-0.5 text-xs font-normal text-muted">{items.length}</span>
          </span>
          <ChevronDown className={`h-4 w-4 text-muted transition ${open ? 'rotate-180' : ''}`} aria-hidden="true" />
        </button>
      </h2>
      {open && (
        <div className="flex flex-col gap-3 border-t border-subtle p-4">
          <p className="text-xs text-muted">Aventuras apagadas ficam aqui por 30 dias. Depois disso somem de vez.</p>
          <label className="flex min-h-11 items-center gap-2 rounded-lg border border-subtle bg-surface px-3 focus-within:border-accent-pri">
            <Search className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Buscar na lixeira"
              aria-label="Buscar na lixeira"
              className="min-w-0 flex-1 bg-transparent text-sm text-primary outline-none placeholder:text-muted"
            />
          </label>
          {shown.length === 0 ? (
            <p className="text-sm text-muted">Nada na lixeira com “{query.trim()}”.</p>
          ) : (
            <ul className="flex flex-col divide-y divide-subtle">
              {shown.map((item) => (
                <li key={item.id} className="flex flex-col gap-2 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between">
                  <div className="min-w-0">
                    <p className="truncate font-prose text-base text-primary">{item.title}</p>
                    <p className="text-xs text-muted">
                      {[
                        `${item.action_count ?? 0} ações`,
                        item.deleted_at ? `apagada em ${fmtDate(item.deleted_at)}` : '',
                        purgeLabel(item.purge_at),
                      ].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  {confirming === item.id ? (
                    <div className="flex shrink-0 flex-wrap items-center gap-2" role="group" aria-label={`Apagar “${item.title}” de vez`}>
                      <span className="text-xs text-red-300">Não tem volta.</span>
                      <button
                        type="button"
                        onClick={() => setConfirming('')}
                        disabled={busy === item.id}
                        className={`min-h-11 rounded-lg border border-subtle px-3 text-xs text-secondary hover:bg-elevated ${focusRing}`}
                      >
                        Cancelar
                      </button>
                      <button
                        type="button"
                        onClick={() => purge(item)}
                        disabled={busy === item.id}
                        className={`min-h-11 rounded-lg bg-red-700 px-3 text-xs font-semibold text-white hover:bg-red-600 disabled:opacity-50 ${focusRing}`}
                      >
                        {busy === item.id ? 'Apagando…' : 'Apagar de vez'}
                      </button>
                    </div>
                  ) : (
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        onClick={() => restore(item)}
                        disabled={busy === item.id}
                        className={`inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-accent-pri/50 px-3 text-xs font-semibold text-accent-pri hover:bg-accent-pri hover:text-canvas disabled:opacity-50 ${focusRing}`}
                      >
                        <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                        {busy === item.id ? 'Restaurando…' : 'Restaurar'}
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirming(item.id)}
                        disabled={busy === item.id}
                        className={`min-h-11 rounded-lg border border-subtle px-3 text-xs text-red-300 hover:bg-red-950/40 disabled:opacity-50 ${focusRing}`}
                      >
                        Apagar de vez
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}
