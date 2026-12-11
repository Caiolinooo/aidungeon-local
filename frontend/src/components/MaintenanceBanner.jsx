import { useEffect, useState } from 'react'
import { Wrench } from 'lucide-react'

import { getMaintenance } from '../api/community.js'
import { maintenanceText, parseMaintenanceEvent } from './notificationsView.js'

const POLL_MS = 60000
const TICK_MS = 15000
export const MAINTENANCE_EVENT = 'aidl:maintenance'

// "Voltamos em ~N min" para todo mundo. Quem está numa partida recebe o aviso
// na hora pelo canal de eventos (o Play repassa como evento da janela); as
// outras telas leem GET /api/maintenance a cada minuto.
export default function MaintenanceBanner() {
  const [state, setState] = useState({ active: false })
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    let alive = true
    const read = () => getMaintenance().then((next) => { if (alive) setState(next) })
    read()
    const poll = setInterval(read, POLL_MS)
    const tick = setInterval(() => setNow(Date.now()), TICK_MS)
    const onEvent = (event) => {
      setState(parseMaintenanceEvent(event.detail))
      setNow(Date.now())
    }
    window.addEventListener(MAINTENANCE_EVENT, onEvent)
    return () => {
      alive = false
      clearInterval(poll)
      clearInterval(tick)
      window.removeEventListener(MAINTENANCE_EVENT, onEvent)
    }
  }, [])

  const text = maintenanceText(state, now)
  if (!text) return null
  return (
    <div
      role="status"
      data-testid="maintenance-banner"
      className="relative z-50 flex shrink-0 items-center justify-center gap-2 bg-amber-500/90 px-4 py-2 text-xs font-semibold text-zinc-950 shadow-md backdrop-blur"
    >
      <Wrench className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>{text}</span>
    </div>
  )
}
