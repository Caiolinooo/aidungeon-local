import { useEffect, useId, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Search, X } from 'lucide-react'

import { searchAll } from '../api/home.js'
import { useDialog } from '../hooks/useDialog.js'
import {
  SEARCH_EVENT, flatResults, groupResults, isSearchShortcut, moveIndex, resultHint, resultTarget,
} from './globalSearch.js'

// Busca global: Ctrl+K (ou o ícone de lupa, via SEARCH_EVENT) abre uma paleta
// que procura em aventuras, mundos, publicações e mods. Setas andam, Enter abre,
// Esc fecha. Fica montada na casca de toda página autenticada (App.jsx).
export default function GlobalSearch() {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    const onKey = (event) => {
      if (!isSearchShortcut(event)) return
      event.preventDefault()
      setOpen((value) => !value)
    }
    const onOpen = () => setOpen(true)
    window.addEventListener('keydown', onKey)
    window.addEventListener(SEARCH_EVENT, onOpen)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener(SEARCH_EVENT, onOpen)
    }
  }, [])

  return open ? <SearchPalette onClose={() => setOpen(false)} /> : null
}

function SearchPalette({ onClose }) {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [state, setState] = useState({ status: 'idle', results: [], minChars: 2 })
  const [active, setActive] = useState(0)
  const dialogRef = useDialog(true, onClose)
  const inputRef = useRef(null)
  const listRef = useRef(null)
  const listId = useId()
  const text = query.trim()
  const groups = groupResults(state.results)
  const flat = flatResults(groups)

  useEffect(() => { inputRef.current?.focus() }, [])

  // Busca com pequena espera; a resposta de uma digitação antiga é descartada.
  useEffect(() => {
    if (text.length < state.minChars) {
      setState((prev) => ({ ...prev, status: 'idle', results: [] }))
      return undefined
    }
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      setState((prev) => ({ ...prev, status: 'loading' }))
      try {
        const data = await searchAll(text, { signal: controller.signal })
        setState({ status: 'done', results: data?.results || [], minChars: data?.min_chars || 2, viewer: data?.viewer || '' })
        setActive(0)
      } catch (error) {
        if (controller.signal.aborted) return
        setState((prev) => ({ ...prev, status: 'error', results: [], message: error.message }))
      }
    }, 180)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [text, state.minChars])

  useEffect(() => {
    listRef.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' })
  }, [active])

  const choose = (item) => {
    if (!item) return
    onClose()
    navigate(resultTarget(item))
  }

  const onKeyDown = (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((current) => moveIndex(current, event.key === 'ArrowDown' ? 1 : -1, flat.length))
    } else if (event.key === 'Home' && flat.length) {
      event.preventDefault()
      setActive(0)
    } else if (event.key === 'End' && flat.length) {
      event.preventDefault()
      setActive(flat.length - 1)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      choose(flat[active])
    }
  }

  const activeId = flat[active] ? `${listId}-${active}` : undefined
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 p-3 pt-[8dvh] backdrop-blur-sm animate-fade-in sm:p-4 sm:pt-[12dvh]"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) {
          event.preventDefault()
          onClose()
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Buscar"
        tabIndex={-1}
        className="flex max-h-[min(70dvh,34rem)] w-full max-w-xl animate-modal-in flex-col overflow-hidden rounded-2xl border border-subtle bg-elevated shadow-2xl outline-none"
      >
        <div className="flex items-center gap-2 border-b border-subtle pl-4 pr-2">
          <Search className="h-4 w-4 shrink-0 text-accent-pri" aria-hidden="true" />
          <input
            ref={inputRef}
            type="search"
            role="combobox"
            aria-expanded={flat.length > 0}
            aria-controls={listId}
            aria-activedescendant={activeId}
            aria-autocomplete="list"
            aria-label="Buscar aventuras, mundos, publicações e mods"
            placeholder="Buscar aventuras, mundos, mods…"
            value={query}
            maxLength={80}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={onKeyDown}
            className="min-h-12 min-w-0 flex-1 bg-transparent text-base text-primary outline-none placeholder:text-muted"
          />
          <button
            type="button"
            onClick={onClose}
            aria-label="Fechar a busca"
            data-dialog-chrome=""
            className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-lg text-secondary transition hover:bg-surface hover:text-primary"
          >
            <X className="h-5 w-5 sm:hidden" aria-hidden="true" />
            <kbd className="hidden rounded-md border border-subtle px-2 py-1 font-sans text-[11px] text-muted sm:inline">Esc</kbd>
          </button>
        </div>

        <div ref={listRef} id={listId} role="listbox" aria-label="Resultados" className="min-h-0 flex-1 overflow-y-auto p-2">
          {groups.map((group) => (
            <div key={group.kind} role="group" aria-label={group.label} className="mb-1">
              <p className="px-2 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-muted">{group.label}</p>
              {group.items.map((item) => {
                const hint = resultHint(item, state.viewer)
                const on = item.index === active
                return (
                  <div
                    key={`${item.kind}:${item.id}`}
                    id={`${listId}-${item.index}`}
                    role="option"
                    aria-selected={on}
                    onPointerMove={() => setActive(item.index)}
                    onClick={() => choose(item)}
                    className={`flex min-h-11 cursor-pointer flex-col justify-center rounded-lg px-3 py-1.5 ${on ? 'bg-accent-pri/15' : ''}`}
                  >
                    <span className={`truncate text-sm font-medium ${on ? 'text-accent-pri' : 'text-primary'}`}>{item.title || 'Sem título'}</span>
                    {hint && <span className="truncate text-xs text-muted">{hint}</span>}
                  </div>
                )
              })}
            </div>
          ))}
          <p className="px-3 py-3 text-sm text-muted" role="status">
            {text.length < state.minChars
              ? `Digite pelo menos ${state.minChars} letras. Busca por título e descrição.`
              : state.status === 'error'
                ? `A busca falhou: ${state.message}`
                : state.status === 'done' && flat.length === 0
                  ? `Nada encontrado para “${text}”.`
                  : state.status === 'loading' && flat.length === 0
                    ? 'Buscando…'
                    : `${flat.length} ${flat.length === 1 ? 'resultado' : 'resultados'} · ↑ ↓ para andar, Enter para abrir`}
          </p>
        </div>
      </div>
    </div>
  )
}
