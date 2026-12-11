import { useEffect, useState } from 'react'
import { Redo2 } from 'lucide-react'

import { redoStatus, redoTurn } from '../api/redo.js'
import { redoButton, redoWatchKey } from './redoView.js'
import { useToast } from './Toast.jsx'

// Botão "Refazer" ao lado do desfazer. Só aparece enquanto o backend guarda o
// último turno desfeito (qualquer ação nova apaga); em mesa compartilhada fica
// travado para quem não é o anfitrião.
export default function RedoButton({ adventureId, actions, generating = false, onRedone }) {
  const toast = useToast()
  const [status, setStatus] = useState(null)
  const [busy, setBusy] = useState(false)
  const watch = redoWatchKey(actions)

  useEffect(() => {
    if (!adventureId || generating) return undefined
    const controller = new AbortController()
    redoStatus(adventureId, { signal: controller.signal })
      .then(setStatus)
      .catch(() => { if (!controller.signal.aborted) setStatus(null) })
    return () => controller.abort()
  }, [adventureId, watch, generating])

  const view = redoButton(status, { busy, generating })
  if (!view.show) return null

  const redo = async () => {
    setBusy(true)
    try {
      await redoTurn(adventureId)
      setStatus(null)
      await onRedone?.()
      toast('Turno refeito.', 'ok')
    } catch (error) {
      setStatus(null)
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <button
      onClick={redo}
      disabled={view.disabled}
      aria-label="Refazer o turno desfeito"
      title={view.title}
      className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-secondary transition hover:bg-elevated hover:text-primary disabled:cursor-not-allowed disabled:opacity-30"
    >
      <Redo2 className="w-4 h-4" />
    </button>
  )
}
