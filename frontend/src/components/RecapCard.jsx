// Cartão "Anteriormente…" acima do feed. Aparece ao reabrir a aventura depois
// de horas (ou quando a mesa andou sem você) e some ao dispensar ou ao jogar.
// É só leitura: nada daqui vira ação nem entra na história.
import { useCallback, useEffect, useRef, useState } from 'react'
import { History, X } from 'lucide-react'
import {
  loadSeenTurns, recapFor, recapNote, saveSeenTurns, turnCount,
} from './recapView.js'

const LONG_TEXT = 320

function tabVisible() {
  return typeof document === 'undefined' || document.visibilityState !== 'hidden'
}

// Decide o cartão uma vez por aventura aberta e mantém "até onde vi" no navegador.
export function useRecap(adventureId, adventure, actions) {
  const [view, setView] = useState(null)
  const checkedRef = useRef('')
  const openTurnsRef = useRef(0)
  const latestRef = useRef({ adventure, actions })
  latestRef.current = { adventure, actions }
  const ready = Boolean(adventureId && adventure && adventure.id === adventureId && Array.isArray(actions))
  const turns = ready ? turnCount(actions) : 0

  useEffect(() => {
    if (!ready) return
    if (checkedRef.current !== adventureId) {
      checkedRef.current = adventureId
      openTurnsRef.current = turns
      setView(recapFor({
        adventure: latestRef.current.adventure,
        actions: latestRef.current.actions,
        nowMs: Date.now(),
        seenTurns: loadSeenTurns(adventureId),
      }))
    } else if (turns > openTurnsRef.current && tabVisible()) {
      // A história seguiu com você na tela: o resumo já cumpriu o papel.
      setView(null)
    }
    // Aba escondida não conta como "vi": na volta o cartão avisa o que andou.
    if (tabVisible()) saveSeenTurns(adventureId, turns)
  }, [ready, adventureId, turns])

  // Voltou para a aba e a mesa andou 5+ turnos: mostra o resumo de novo.
  useEffect(() => {
    if (!ready) return undefined
    const onVisible = () => {
      if (!tabVisible()) return
      const { adventure: adv, actions: list } = latestRef.current
      const now = turnCount(list)
      const next = recapFor({ adventure: adv, actions: list, nowMs: Date.now(), seenTurns: loadSeenTurns(adventureId) })
      if (next?.reason === 'behind') {
        openTurnsRef.current = now
        setView(next)
      }
      saveSeenTurns(adventureId, now)
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [ready, adventureId])

  const dismiss = useCallback(() => setView(null), [])
  return { view: ready ? view : null, dismiss }
}

export default function RecapCard({ view, onDismiss, widthClass = '' }) {
  const [expanded, setExpanded] = useState(false)
  if (!view?.text) return null
  const note = recapNote(view)
  const long = view.text.length > LONG_TEXT
  return (
    <section
      aria-label="Anteriormente: resumo da história até aqui"
      className="shrink-0 border-b border-accent-pri/25 bg-surface/90 px-4 py-3"
    >
      <div className={`mx-auto flex w-full min-w-0 items-start gap-3 ${widthClass}`}>
        <History className="mt-0.5 h-4 w-4 shrink-0 text-accent-pri" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h2 className="display-serif text-sm font-semibold text-primary">Anteriormente…</h2>
          {note && <p className="text-[11px] text-muted">{note}</p>}
          <p
            className={`mt-1 whitespace-pre-wrap break-words font-prose text-sm leading-relaxed text-secondary ${
              expanded ? 'max-h-[40dvh] overflow-y-auto pr-1' : 'line-clamp-4'
            }`}
          >
            {view.text}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
            {long && (
              <button
                type="button"
                onClick={() => setExpanded((value) => !value)}
                aria-expanded={expanded}
                className="min-h-8 font-semibold text-accent-pri hover:underline"
              >
                {expanded ? 'Mostrar menos' : 'Ler tudo'}
              </button>
            )}
            <span>Só para lembrar: não entra na história.</span>
          </div>
        </div>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dispensar o resumo"
          title="Dispensar"
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-secondary transition hover:bg-elevated hover:text-primary sm:h-9 sm:w-9"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
    </section>
  )
}
