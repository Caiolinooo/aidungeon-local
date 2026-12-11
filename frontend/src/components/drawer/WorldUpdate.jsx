import { useEffect, useState } from 'react'

import { applyWorldUpdate, previewWorldUpdate } from '../../api/studio.js'
import { updateView } from './worldUpdate.js'

/**
 * Aviso de versão nova do mundo de onde o save nasceu. Mostra o que entra, muda
 * e sai antes de aplicar; a atualização aparece em "Edições recentes" e pode ser
 * desfeita. `refreshKey` muda quando o painel grava algo.
 */
export default function WorldUpdate({ adventureId, busy, onRun, refreshKey }) {
  const [preview, setPreview] = useState(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (!adventureId) return undefined
    let alive = true
    previewWorldUpdate(adventureId)
      .then((data) => { if (alive) setPreview(data) })
      .catch(() => { if (alive) setPreview(null) })
    return () => { alive = false }
  }, [adventureId, refreshKey])

  const view = updateView(preview)
  if (!view) return null

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2" data-testid="world-update">
      <div className="break-words text-xs font-semibold text-primary">{view.title}</div>
      {open && (
        <div className="flex flex-col gap-1 text-[11px] text-secondary">
          {view.groups.map((group) => (
            <div key={group.key}>
              <span className="font-semibold text-primary">{group.title}</span>
              <ul className="ml-3 list-disc break-words">
                {group.lines.map((line) => <li key={line}>{line}</li>)}
              </ul>
            </div>
          ))}
          {view.keeps.length > 0 && (
            <div>
              <span className="font-semibold text-primary">O save mantém</span>
              <ul className="ml-3 list-disc break-words">
                {view.keeps.map((line) => <li key={line}>{line}</li>)}
              </ul>
            </div>
          )}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="rounded-lg border border-subtle px-2 py-1 text-[11px] font-semibold text-secondary hover:border-accent-pri"
          onClick={() => setOpen((value) => !value)}
        >
          {open ? 'Esconder o que muda' : 'Ver o que muda'}
        </button>
        <button
          type="button"
          disabled={busy}
          className="rounded-lg bg-accent-pri px-2 py-1 text-[11px] font-semibold text-canvas disabled:opacity-40"
          onClick={() => onRun(async () => {
            const data = await applyWorldUpdate(adventureId)
            setPreview(null)
            return data.sim
          })}
        >
          {view.button}
        </button>
      </div>
      <p className="text-[11px] text-muted">Dá para desfazer depois, em "Edições recentes".</p>
    </div>
  )
}
