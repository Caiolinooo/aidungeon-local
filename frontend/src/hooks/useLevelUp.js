import { useCallback, useEffect, useRef, useState } from 'react'
import { LEVEL_UP_EVENT, levelUpStep, pendingPoints } from '../components/levelUpView.js'

// Cartão de evolução: abre sozinho quando um turno sobe o nível do personagem
// do jogador e pode ser reaberto (atalho Personagem com pontos sem gastar,
// botão "Evoluir" da ficha). `chips` são os resultados ao vivo dos turnos e
// `hud` a leitura de /sim/hud.
export default function useLevelUp(adventureId, chips, hud) {
  const [open, setOpen] = useState(false)
  const memory = useRef({ id: null, state: null })

  useEffect(() => {
    if (memory.current.id !== adventureId) {
      memory.current = { id: adventureId, state: null }
      setOpen(false)
    }
    const step = levelUpStep(memory.current.state, chips, hud)
    memory.current.state = step.memory
    if (step.open) setOpen(true)
  }, [adventureId, chips, hud])

  useEffect(() => {
    const show = () => setOpen(true)
    window.addEventListener(LEVEL_UP_EVENT, show)
    return () => window.removeEventListener(LEVEL_UP_EVENT, show)
  }, [])

  const show = useCallback(() => setOpen(true), [])
  const close = useCallback(() => setOpen(false), [])
  return { open, show, close, pending: pendingPoints(hud).total }
}
