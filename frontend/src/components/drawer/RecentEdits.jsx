import { useCallback, useEffect, useState } from 'react'

import { listEdits, undoEdit } from '../../api/studio.js'
import { editRows } from './recentEdits.js'

const LINK = 'shrink-0 rounded-lg border border-subtle px-2 py-0.5 text-[11px] font-semibold text-accent-pri hover:border-accent-pri disabled:opacity-40'

/**
 * Edições que o dono fez nos painéis (cards criados, alterados e apagados,
 * fichas de jogo, missões, facções, arcos, eventos, mundo, mapa), com Desfazer. Desfazer devolve só aquele registro: nenhum turno sai.
 * `refreshKey` muda quando o painel grava algo, para a lista recarregar.
 */
export default function RecentEdits({ adventureId, busy, onRun, refreshKey }) {
  const [edits, setEdits] = useState([])
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    if (!adventureId) return
    listEdits(adventureId)
      .then((data) => { setEdits(data.edits || []); setError('') })
      .catch((err) => setError(err.message))
  }, [adventureId])
  useEffect(() => { load() }, [load, refreshKey])

  const rows = editRows(edits)
  if (rows.length === 0 && !error) return null
  const shown = open ? rows : rows.slice(0, 4)

  return (
    <div className="flex flex-col gap-2" data-testid="recent-edits">
      <div className="flex items-center justify-between gap-2">
        <div className="text-[11px] font-semibold text-secondary">Edições recentes</div>
        {rows.length > 4 && (
          <button type="button" className="text-[11px] text-info hover:underline" onClick={() => setOpen((value) => !value)}>
            {open ? 'Mostrar menos' : `Ver todas (${rows.length})`}
          </button>
        )}
      </div>
      {error && <p className="text-[11px] text-danger-300" role="alert">{error}</p>}
      <ul className="flex flex-col gap-1">
        {shown.map((row) => (
          <li key={row.id} className="flex items-start justify-between gap-2 rounded-lg bg-elevated p-2">
            <div className="min-w-0">
              <div className={`break-words text-xs ${row.state === 'undone' ? 'text-muted line-through' : 'text-primary'}`}>{row.label}</div>
              <div className="text-[11px] text-muted">{row.detail}</div>
              {row.hint && <div className="text-[11px] text-muted">{row.hint}</div>}
            </div>
            {row.state === 'open' && (
              <button
                type="button"
                disabled={busy}
                className={LINK}
                aria-label={`Desfazer: ${row.label}`}
                onClick={() => onRun(async () => {
                  const data = await undoEdit(adventureId, row.id)
                  setEdits(data.edits || [])
                  return data.sim
                })}
              >
                Desfazer
              </button>
            )}
          </li>
        ))}
      </ul>
      <p className="text-[11px] text-muted">Desfazer devolve só aquele registro. Os turnos da história ficam como estão.</p>
    </div>
  )
}
