// Menu "…" de um trecho do feed: Copiar, Ouvir, Editar e "Conversar com <nome>".
// Fecha com Esc, clique fora ou escolha; o foco volta ao botão.
import { useEffect, useRef, useState } from 'react'
import { Copy, Edit2, MessageCircle, MoreHorizontal, Square, Volume2 } from 'lucide-react'
import { menuOpensUp } from './feedTalk.js'

const ICONS = { copy: Copy, listen: Volume2, edit: Edit2 }

export default function TurnMenu({ items, onSelect, narrating = false }) {
  const [open, setOpen] = useState(false)
  const [up, setUp] = useState(false)
  const rootRef = useRef(null)
  const buttonRef = useRef(null)
  const listRef = useRef(null)

  useEffect(() => {
    if (!open) return undefined
    // Área do feed baixa (celular): rola o mínimo para o menu aparecer inteiro.
    listRef.current?.scrollIntoView({ block: 'nearest' })
    listRef.current?.querySelector('[role="menuitem"]:not(:disabled)')?.focus({ preventScroll: true })
    const onKey = (event) => {
      if (event.key !== 'Escape') return
      event.stopPropagation()
      setOpen(false)
      buttonRef.current?.focus()
    }
    const onPointer = (event) => {
      if (!rootRef.current?.contains(event.target)) setOpen(false)
    }
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('pointerdown', onPointer, true)
    return () => {
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('pointerdown', onPointer, true)
    }
  }, [open])

  // Sem espaço embaixo (trecho colado no campo de texto), o menu abre para cima.
  const toggle = () => {
    if (!open) {
      const rect = buttonRef.current?.getBoundingClientRect()
      const bounds = buttonRef.current?.closest('main')?.getBoundingClientRect()
      setUp(menuOpensUp({
        top: rect?.top,
        bottom: rect?.bottom,
        boundsTop: bounds?.top ?? 0,
        boundsBottom: bounds?.bottom ?? window.innerHeight,
        count: items.length,
      }))
    }
    setOpen((value) => !value)
  }

  const onListKey = (event) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    event.preventDefault()
    const nodes = [...(listRef.current?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [])]
    if (nodes.length === 0) return
    const at = nodes.indexOf(document.activeElement)
    const step = event.key === 'ArrowDown' ? 1 : -1
    nodes[(at + step + nodes.length) % nodes.length].focus()
  }

  return (
    <div ref={rootRef} className="absolute right-2 top-1 z-20">
      <button
        ref={buttonRef}
        type="button"
        onClick={toggle}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Ações deste trecho"
        title="Ações deste trecho"
        className={`flex h-9 w-9 items-center justify-center rounded-lg border border-subtle bg-surface text-secondary transition hover:bg-elevated hover:text-primary focus-visible:opacity-100 ${
          open ? 'opacity-100' : 'sm:opacity-0 sm:group-hover:opacity-100'
        }`}
      >
        <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
      </button>
      {open && (
        <div
          ref={listRef}
          role="menu"
          aria-label="Ações deste trecho"
          onKeyDown={onListKey}
          className={`absolute right-0 w-64 max-w-[calc(100vw-2rem)] rounded-xl border border-subtle bg-surface p-1 font-sans text-sm not-italic shadow-2xl ${
            up ? 'bottom-full mb-1' : 'top-full mt-1'
          }`}
        >
          {items.map((item) => {
            const Icon = item.card ? MessageCircle : item.id === 'listen' && narrating ? Square : ICONS[item.id] || Copy
            return (
              <button
                key={item.id}
                type="button"
                role="menuitem"
                disabled={item.disabled}
                onClick={() => {
                  setOpen(false)
                  buttonRef.current?.focus()
                  onSelect(item)
                }}
                className="flex min-h-11 w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm leading-snug text-secondary transition hover:bg-elevated hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-9"
              >
                <Icon className="h-4 w-4 shrink-0 text-accent-pri" aria-hidden="true" />
                <span className="min-w-0 break-words">{item.label}</span>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
