import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const DEBOUNCE_MS = 350

// Lê GET /adventures/{id}/sim/hud ao montar e sempre que `trigger` muda
// (rolagem, fim do turno, desfazer, refazer...). Um pedido por vez; gatilhos
// que chegam durante o pedido viram uma única releitura no fim. Num backend
// antigo (404/405) para de pedir e devolve null.
export default function useSimHud(adventureId, trigger) {
  const [hud, setHud] = useState(null)
  const stateRef = useRef({ id: null, inFlight: false, dirty: false, unavailable: false, timer: null })

  useEffect(() => {
    const st = stateRef.current
    if (st.id !== adventureId) {
      if (st.timer) clearTimeout(st.timer)
      stateRef.current = { id: adventureId, inFlight: false, dirty: false, unavailable: false, timer: null }
      setHud(null)
    }
  }, [adventureId])

  useEffect(() => {
    if (!adventureId) return undefined
    const st = stateRef.current
    if (st.unavailable) return undefined
    const run = () => {
      const cur = stateRef.current
      cur.timer = null
      if (cur.id !== adventureId || cur.unavailable) return
      if (cur.inFlight) {
        cur.dirty = true
        return
      }
      cur.inFlight = true
      cur.dirty = false
      api.simHud(adventureId).then((data) => {
        if (stateRef.current !== cur) return
        setHud(data && typeof data === 'object' ? data : null)
      }).catch((e) => {
        if (stateRef.current !== cur) return
        if (e?.status === 404 || e?.status === 405) {
          cur.unavailable = true
          setHud(null)
        }
        // Outras falhas: mantém a última leitura.
      }).finally(() => {
        if (stateRef.current !== cur) return
        cur.inFlight = false
        if (cur.dirty && !cur.unavailable) {
          cur.dirty = false
          cur.timer = setTimeout(run, DEBOUNCE_MS)
        }
      })
    }
    if (st.timer) clearTimeout(st.timer)
    st.timer = setTimeout(run, DEBOUNCE_MS)
    return undefined
  }, [adventureId, trigger])

  useEffect(() => () => {
    const st = stateRef.current
    if (st.timer) clearTimeout(st.timer)
    st.id = null
  }, [])

  return hud
}
