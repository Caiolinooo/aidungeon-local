import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { SlidersHorizontal, X } from 'lucide-react'
import { api } from '../api.js'
import { useDialog } from '../hooks/useDialog.js'
import { backdropCls, headerBtnCls, labelCls, panelTitleCls } from './modalUi.jsx'
import { useToast } from './Toast.jsx'

const selectCls = 'min-h-11 w-full rounded-lg border border-subtle bg-elevated px-3 text-sm text-primary outline-none focus:border-accent-pri disabled:opacity-60 sm:min-h-10'

const DEFAULTS = { max_tokens: 300, temperature: 0.85, auto_narrate: false, auto_see: false }
function popoverStyle(trigger) {
  const rect = trigger.getBoundingClientRect()
  const mobile = window.matchMedia('(max-width: 767px)').matches
  if (mobile) {
    const header = trigger.closest('header')
    const bottom = header ? header.getBoundingClientRect().bottom : rect.bottom
    return { top: Math.round(bottom + 8) }
  }
  const top = Math.round(rect.bottom + 8)
  const right = Math.max(12, Math.round(window.innerWidth - rect.right))
  const width = Math.min(400, window.innerWidth - 24)
  if (window.innerWidth - right - width < 12) return { top, left: 12 }
  return { top, right }
}

export default function GenerationPreferences({
  adventure, onSaved, open: openProp, onOpenChange, anchorRef, hideTrigger = false,
}) {
  const toast = useToast()
  const triggerRef = useRef(null)
  // Aberto por fora (menu ⋯ da partida) ou pelo próprio botão.
  const [openState, setOpenState] = useState(false)
  const controlled = openProp !== undefined
  const open = controlled ? Boolean(openProp) : openState
  const setOpen = (next) => {
    const value = typeof next === 'function' ? next(open) : next
    if (!controlled) setOpenState(value)
    onOpenChange?.(value)
  }
  const anchorEl = () => anchorRef?.current || triggerRef.current
  const [anchor, setAnchor] = useState(null)
  const [saving, setSaving] = useState(false)
  const stored = adventure?.ui_state?._generation || {}
  const value = { ...DEFAULTS, ...stored }

  useEffect(() => {
    if (!open) return undefined
    const place = () => {
      if (anchorEl()) setAnchor(popoverStyle(anchorEl()))
    }
    place()
    window.addEventListener('resize', place)
    window.visualViewport?.addEventListener('resize', place)
    return () => {
      window.removeEventListener('resize', place)
      window.visualViewport?.removeEventListener('resize', place)
    }
  }, [open])
  // Esc fecha, Tab fica dentro do painel e o foco volta a quem abriu.
  const dialogRef = useDialog(open && Boolean(anchor), () => setOpen(false))

  const toggle = () => {
    if (anchorEl()) setAnchor(popoverStyle(anchorEl()))
    setOpen((current) => !current)
  }

  const save = async (patch) => {
    const next = { ...value, ...patch }
    setSaving(true)
    try {
      const state = { ...(adventure.ui_state || {}), _generation: next }
      await api.putUiState(adventure.id, state)
      onSaved(state)
    } catch (e) {
      toast(e.message || 'Não foi possível salvar as preferências.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="relative shrink-0">
      {!hideTrigger && (
        <button
          ref={triggerRef}
          type="button"
          onClick={toggle}
          aria-label="Preferências desta aventura"
          aria-expanded={open}
          title="Resposta, voz e imagem desta aventura"
          className="flex h-9 w-9 items-center justify-center rounded-full border border-subtle bg-surface text-secondary transition hover:bg-elevated hover:text-primary sm:h-10 sm:w-10"
        >
          <SlidersHorizontal className="h-4 w-4 text-accent-pri" />
        </button>
      )}
      {open && anchor && createPortal(
        <div className="fixed inset-0 z-50">
          <button
            type="button"
            tabIndex={-1}
            className={`absolute inset-0 cursor-default ${backdropCls}`}
            aria-label="Fechar preferências"
            onClick={() => setOpen(false)}
          />
          <section
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            aria-label="Preferências desta aventura"
            tabIndex={-1}
            style={anchor}
            className="fixed z-10 flex max-h-[min(70dvh,var(--app-height,100dvh))] max-w-[min(25rem,calc(100vw-1.5rem))] animate-modal-in flex-col overflow-hidden rounded-2xl border border-subtle bg-surface shadow-2xl outline-none max-md:inset-x-3 md:w-[min(25rem,calc(100vw-1.5rem))]"
          >
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle py-1.5 pl-4 pr-1.5">
              <div className="flex min-w-0 items-center gap-2.5">
                <SlidersHorizontal className="h-5 w-5 shrink-0 text-accent-pri" aria-hidden="true" />
                <div className="min-w-0">
                  <h2 className={panelTitleCls}>Desta aventura</h2>
                  <p className="truncate text-xs text-muted">Não altera os padrões globais.</p>
                </div>
              </div>
              <button type="button" onClick={() => setOpen(false)} aria-label="Fechar preferências" data-dialog-chrome="" className={headerBtnCls}>
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
              <label className="block">
                <span className={`${labelCls} mb-1.5`}>Tamanho da resposta</span>
                <select
                  value={value.max_tokens}
                  disabled={saving}
                  onChange={(e) => save({ max_tokens: Number(e.target.value) })}
                  className={selectCls}
                >
                  <option value={180}>Curta</option>
                  <option value={300}>Média</option>
                  <option value={600}>Longa</option>
                </select>
              </label>
              <label className="block">
                <span className={`${labelCls} mb-1.5`}>Criatividade</span>
                <select
                  value={value.temperature}
                  disabled={saving}
                  onChange={(e) => save({ temperature: Number(e.target.value) })}
                  className={selectCls}
                >
                  <option value={0.45}>Mais fiel</option>
                  <option value={0.85}>Equilibrada</option>
                  <option value={1.15}>Mais criativa</option>
                </select>
              </label>
              <div>
                <label className="flex min-h-11 cursor-pointer items-center gap-2.5 text-sm text-primary sm:min-h-9">
                  <input type="checkbox" className="h-4 w-4 accent-accent-600" checked={value.auto_narrate} disabled={saving} onChange={(e) => save({ auto_narrate: e.target.checked })} />
                  Narrar novas respostas em voz alta
                </label>
                <label className="flex min-h-11 cursor-pointer items-center gap-2.5 text-sm text-primary sm:min-h-9">
                  <input type="checkbox" className="h-4 w-4 accent-accent-600" checked={value.auto_see} disabled={saving} onChange={(e) => save({ auto_see: e.target.checked })} />
                  Gerar imagem após novas respostas
                </label>
              </div>
            </div>
          </section>
        </div>,
        document.body,
      )}
    </div>
  )
}
