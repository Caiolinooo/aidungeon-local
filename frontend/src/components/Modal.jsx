import { useEffect, useId, useRef, useState } from 'react'
import { Minus, X } from 'lucide-react'
import { useDialog } from '../hooks/useDialog.js'

// Modal genérico: overlay escuro + painel central; fecha no clique fora ou no ✕.
// minimizable default true em modais grandes (wide). Minimizado = chip fixo no
// canto inferior direito; o painel usa display:none e não desmonta.
// Passe minimized + onMinimizedChange para controlar; senão o estado é interno.
// No celular o painel é uma folha presa embaixo, de ponta a ponta. `icon` e
// `subtitle` enriquecem o cabeçalho; `footer` fica fixo abaixo da rolagem, para
// a ação principal não sumir em formulários longos. `layer`: "raised" abre por
// cima da gaveta e das paletas (z-50); "top" fica acima de tudo (perguntas).
const LAYERS = { base: 'z-40', raised: 'z-[60]', top: 'z-[70]' }
const chromeBtn = 'inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-secondary transition hover:bg-surface hover:text-primary'

export default function Modal({
  title,
  subtitle,
  icon: Icon,
  footer,
  onClose,
  children,
  wide = false,
  minimizable,
  minimized,
  onMinimizedChange,
  layer = 'base',
  bodyClassName = '',
}) {
  const z = LAYERS[layer] || LAYERS.base
  const canMinimize = minimizable ?? Boolean(wide)
  const [internalMinimized, setInternalMinimized] = useState(false)
  const controlled = minimized !== undefined
  const isMinimized = controlled ? Boolean(minimized) : internalMinimized
  const restoreRef = useRef(null)
  const titleId = useId()
  const dialogRef = useDialog(!isMinimized, onClose)

  const setMinimized = (next) => {
    const value = typeof next === 'function' ? next(isMinimized) : next
    if (!controlled) setInternalMinimized(value)
    onMinimizedChange?.(value)
  }

  useEffect(() => {
    if (isMinimized) restoreRef.current?.focus()
  }, [isMinimized])

  return (
    <>
      <div
        className={`fixed inset-0 ${z} flex items-end justify-center bg-black/60 backdrop-blur-sm animate-fade-in sm:items-center sm:p-4`}
        style={isMinimized ? { display: 'none' } : undefined}
        onPointerDown={(e) => {
          if (e.target === e.currentTarget) {
            e.preventDefault()
            onClose?.()
          }
        }}
      >
        <div
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby={title ? titleId : undefined}
          tabIndex={-1}
          className={`modal-panel flex max-h-[min(92dvh,var(--app-height,92dvh))] w-full animate-modal-in flex-col overflow-hidden rounded-t-2xl border border-subtle bg-elevated shadow-2xl outline-none sm:max-h-[min(88dvh,var(--app-height,88dvh))] sm:rounded-2xl ${
            wide ? 'sm:max-w-2xl' : 'sm:max-w-lg'
          }`}
        >
          <div aria-hidden="true" className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-zinc-600 sm:hidden" />
          <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle py-2 pl-5 pr-2 sm:py-2.5 sm:pr-3">
            <div className="flex min-w-0 flex-1 items-center gap-2.5">
              {Icon && <Icon className="h-5 w-5 shrink-0 text-accent-pri" aria-hidden="true" />}
              <div className="min-w-0">
                <h2 id={titleId} className="truncate text-base font-semibold tracking-wide text-primary sm:text-lg">{title}</h2>
                {subtitle && <p className="truncate text-xs text-muted">{subtitle}</p>}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              {canMinimize && (
                <button
                  type="button"
                  onClick={() => setMinimized(true)}
                  data-dialog-chrome=""
                  className={chromeBtn}
                  aria-label="Minimizar"
                >
                  <Minus className="h-5 w-5" aria-hidden="true" />
                </button>
              )}
              <button
                type="button"
                onClick={onClose}
                data-dialog-chrome=""
                className={chromeBtn}
                aria-label="Fechar"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
          </div>
          <div className={`min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4 ${footer ? '' : 'pb-[max(1rem,env(safe-area-inset-bottom))] sm:pb-4'} ${bodyClassName}`}>{children}</div>
          {footer && (
            <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-subtle px-5 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3 sm:pb-3">
              {footer}
            </div>
          )}
        </div>
      </div>
      {isMinimized && (
        <div className={`fixed bottom-[max(1rem,env(safe-area-inset-bottom))] right-4 ${z} flex max-w-[min(20rem,calc(100vw-2rem))] items-center gap-2 rounded-full border border-subtle bg-elevated py-1.5 pl-3 pr-1.5 shadow-2xl`}>
          <span className="truncate text-sm font-medium text-primary">{title}</span>
          <button
            ref={restoreRef}
            type="button"
            onClick={() => setMinimized(false)}
            className="shrink-0 rounded-full bg-accent-pri px-3 py-1 text-xs font-semibold text-canvas hover:bg-accent-hov"
            aria-label="Restaurar"
          >
            Restaurar
          </button>
        </div>
      )}
    </>
  )
}
