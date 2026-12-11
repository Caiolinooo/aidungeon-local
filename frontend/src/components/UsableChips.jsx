// Fileira "Usar" acima do compositor: consumíveis da mochila e poderes do
// personagem (GET /sim). Tocar num atalho escreve "Uso <nome>" no campo como
// ação; o envio segue o caminho normal do turno, com rolagem e narração.
// Recolhível; a escolha fica neste navegador.
import { useEffect, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, FlaskConical, Zap } from 'lucide-react'
import { api } from '../api.js'
import { usableChips } from './composerView.js'

const OPEN_KEY = 'aidl:usables:open'
const REFRESH_MS = 600

function readOpen() {
  try {
    return localStorage.getItem(OPEN_KEY) !== '0'
  } catch {
    return true
  }
}

export default function UsableChips({ adventureId, refreshKey, disabled = false, onPick }) {
  const [chips, setChips] = useState([])
  const [open, setOpen] = useState(readOpen)
  // Recolhida, a fileira não relê a cada turno: marca e relê ao abrir.
  const staleRef = useRef(false)
  const loadedForRef = useRef('')
  const openRef = useRef(open)
  openRef.current = open

  useEffect(() => {
    if (!adventureId) return undefined
    let cancelled = false
    const first = loadedForRef.current !== adventureId
    if (first) setChips([])
    if (!first && !openRef.current) {
      staleRef.current = true
      return undefined
    }
    const timer = setTimeout(() => {
      loadedForRef.current = adventureId
      staleRef.current = false
      api.simGet(adventureId)
        .then((view) => { if (!cancelled) setChips(usableChips(view)) })
        .catch(() => { /* sem motor ou servidor antigo: fica sem atalhos */ })
    }, first ? 0 : REFRESH_MS)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [adventureId, refreshKey])

  useEffect(() => {
    if (!open || !staleRef.current || !adventureId) return undefined
    let cancelled = false
    staleRef.current = false
    api.simGet(adventureId)
      .then((view) => { if (!cancelled) setChips(usableChips(view)) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [open, adventureId])

  if (chips.length === 0) return null

  const toggle = () => {
    setOpen((value) => {
      const next = !value
      try { localStorage.setItem(OPEN_KEY, next ? '1' : '0') } catch { /* sem storage */ }
      return next
    })
  }

  return (
    <div className="mb-2 flex items-center gap-1.5 overflow-x-auto pb-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        title={open ? 'Esconder itens e poderes' : 'Mostrar itens e poderes'}
        className="flex min-h-11 shrink-0 items-center gap-1 rounded-full px-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted transition hover:text-primary sm:min-h-8"
      >
        {open
          ? <ChevronDown className="h-3 w-3" aria-hidden="true" />
          : <ChevronRight className="h-3 w-3" aria-hidden="true" />}
        <span>Usar{open ? '' : ` (${chips.length})`}</span>
      </button>
      {open && chips.map((chip) => {
        const Icon = chip.kind === 'power' ? Zap : FlaskConical
        return (
          <button
            key={chip.key}
            type="button"
            onClick={() => onPick?.(chip)}
            disabled={disabled || !chip.ready}
            title={chip.hint}
            aria-label={`${chip.kind === 'power' ? 'Poder' : 'Item'}: ${chip.label}. ${chip.ready ? 'Escrever no campo' : chip.hint}`}
            className={`flex min-h-11 max-w-[14rem] shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 text-left text-xs transition disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-8 ${
              chip.kind === 'power'
                ? 'border-accent-pri/35 bg-accent-pri/10 text-accent-pri hover:bg-accent-pri/20'
                : 'border-subtle bg-elevated text-secondary hover:border-accent-pri hover:text-primary'
            }`}
          >
            <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">{chip.label}</span>
          </button>
        )
      })}
    </div>
  )
}
