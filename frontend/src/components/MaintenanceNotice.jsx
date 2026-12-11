import { useEffect, useState } from 'react'

import { clearMaintenance, getMaintenance, postMaintenance } from '../api/community.js'
import { MAINTENANCE_EVENT } from './MaintenanceBanner.jsx'
import { maintenanceText } from './notificationsView.js'
import { useToast } from './Toast.jsx'

const inputCls = 'rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm outline-none focus:border-emerald-600'

// Admin: avisa todas as telas abertas que o servidor vai reiniciar.
export default function MaintenanceNotice() {
  const toast = useToast()
  const [minutes, setMinutes] = useState(5)
  const [message, setMessage] = useState('')
  const [state, setState] = useState({ active: false })
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    getMaintenance().then(setState)
  }, [])

  const run = async (fn, done) => {
    setBusy(true)
    try {
      const next = await fn()
      setState(next)
      // Esta aba mostra (ou tira) o banner na hora, sem esperar a próxima leitura.
      window.dispatchEvent(new CustomEvent(MAINTENANCE_EVENT, { detail: next }))
      toast(done)
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="maintenance-notice">
      <h2 className="mb-1 text-sm font-semibold uppercase tracking-wide text-zinc-500">Aviso de manutenção</h2>
      <p className="mb-3 text-sm text-zinc-500">
        Mostra «Voltamos em ~N min» no topo de todas as telas abertas, antes de você reiniciar o servidor.
      </p>
      <div className="flex flex-col gap-2 sm:flex-row">
        <label className="flex items-center gap-2 text-sm text-zinc-300">
          <input
            type="number" min={1} max={1440} value={minutes} aria-label="Minutos"
            onChange={(event) => setMinutes(event.target.value)}
            className={`${inputCls} w-24`}
          />
          min
        </label>
        <input
          value={message} maxLength={200} aria-label="Motivo" placeholder="Motivo (opcional)"
          onChange={(event) => setMessage(event.target.value)}
          className={`${inputCls} min-w-0 flex-1`}
        />
        <button
          type="button"
          disabled={busy || !(Number(minutes) >= 1)}
          onClick={() => run(() => postMaintenance(Math.round(Number(minutes)), message), 'Aviso enviado.')}
          className="rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-600 disabled:opacity-50"
        >
          Avisar
        </button>
      </div>
      {state.active && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-sm text-amber-300">
          <span>No ar: {maintenanceText(state)}</span>
          <button
            type="button"
            disabled={busy}
            onClick={() => run(clearMaintenance, 'Aviso retirado.')}
            className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50"
          >
            Tirar o aviso
          </button>
        </div>
      )}
    </section>
  )
}
