import { useState } from 'react'
import { Search, X } from 'lucide-react'

import { ADVENTURE_SORTS, activityTiles, fallbackArt, initialOf } from '../pages/homeEntry.js'

const focusRing =
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-pri'

// Filtro por texto e ordem da lista de saves da Home.
export function SavesToolbar({ query, onQuery, sort, onSort }) {
  return (
    <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
      <label className="flex min-h-11 min-w-0 flex-1 items-center gap-2 rounded-lg border border-subtle bg-surface px-3 focus-within:border-accent-pri">
        <Search className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
        <input
          type="search"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          placeholder="Filtrar aventuras"
          aria-label="Filtrar aventuras por texto"
          className="min-w-0 flex-1 bg-transparent text-sm text-primary outline-none placeholder:text-muted"
        />
      </label>
      <label className="flex min-h-11 shrink-0 items-center gap-2 text-xs text-muted">
        Ordenar
        <select
          value={sort}
          onChange={(event) => onSort(event.target.value)}
          className={`min-h-11 rounded-lg border border-subtle bg-surface px-3 text-sm text-primary ${focusRing}`}
        >
          {ADVENTURE_SORTS.map((option) => (
            <option key={option.id} value={option.id}>{option.label}</option>
          ))}
        </select>
      </label>
    </div>
  )
}

// Faixa "Comece por aqui": só para a conta que ainda não tem nenhuma aventura.
export function StarterStrip({ worlds, busyId, onPlay, onDismiss }) {
  if (!worlds?.length) return null
  return (
    <section aria-labelledby="home-starters" className="rounded-3xl border border-accent-pri/40 bg-accent-pri/5 p-4 sm:p-6">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent-pri">Primeira aventura</p>
          <h2 id="home-starters" className="font-prose text-2xl font-semibold text-primary sm:text-3xl">Comece por aqui</h2>
          <p className="mt-1 text-sm text-secondary">Mundos prontos para jogar agora: escolha um e monte seu personagem.</p>
        </div>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dispensar a faixa Comece por aqui"
          title="Dispensar"
          className={`flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full border border-subtle bg-surface text-secondary hover:bg-elevated hover:text-primary ${focusRing}`}
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
      <ul className="-mx-4 mt-4 flex snap-x gap-3 overflow-x-auto px-4 pb-1 sm:mx-0 sm:grid sm:grid-cols-2 sm:overflow-visible sm:px-0 lg:grid-cols-3">
        {worlds.map((world) => (
          <li key={world.key} className="w-[78%] shrink-0 snap-start sm:w-auto">
            <button
              type="button"
              onClick={() => onPlay(world)}
              disabled={busyId === world.id}
              className={`group flex h-full w-full items-stretch gap-3 overflow-hidden rounded-2xl border border-subtle bg-elevated text-left transition hover:border-accent-pri/60 disabled:opacity-60 ${focusRing}`}
            >
              <StripCover src={world.cover} title={world.title} />
              <span className="flex min-w-0 flex-1 flex-col gap-1 py-3 pr-3">
                <span className="font-prose text-base font-semibold leading-snug text-primary group-hover:text-accent-pri">{world.title}</span>
                {world.description && <span className="line-clamp-2 text-xs text-muted">{world.description}</span>}
                <span className="mt-auto pt-1 text-xs font-semibold text-accent-pri">{busyId === world.id ? 'Abrindo…' : 'Jogar →'}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function StripCover({ src, title }) {
  const [broken, setBroken] = useState(false)
  return (
    <span aria-hidden="true" className="relative block w-20 shrink-0 overflow-hidden" style={{ background: fallbackArt(title) }}>
      {src && !broken ? (
        <img src={src} alt="" loading="lazy" onError={() => setBroken(true)} className="absolute inset-0 h-full w-full object-cover" />
      ) : (
        <span className="absolute inset-0 flex items-center justify-center font-prose text-3xl font-semibold text-white/40">{initialOf(title)}</span>
      )}
    </span>
  )
}

// "Minha atividade": números da conta vindos de GET /api/users/me/stats.
export function ActivityCard({ stats }) {
  const tiles = activityTiles(stats)
  if (!tiles.length) return null
  return (
    <section aria-labelledby="home-activity" className="rounded-2xl border border-subtle bg-surface/60 p-4">
      <h2 id="home-activity" className="text-xs font-semibold uppercase tracking-wide text-muted">Minha atividade</h2>
      <dl className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {tiles.map((tile) => (
          <div key={tile.label} className="min-w-0">
            <dd className="truncate font-prose text-2xl font-semibold text-primary">{tile.value}</dd>
            <dt className="text-xs text-secondary">{tile.label}</dt>
            {tile.hint && <p className="text-[11px] text-muted">{tile.hint}</p>}
          </div>
        ))}
      </dl>
    </section>
  )
}

// Aviso logo depois de apagar: a aventura foi para a lixeira e dá para desfazer.
export function UndoDeleteBar({ item, busy, onUndo, onDismiss }) {
  if (!item) return null
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-4 z-40 flex justify-center px-3">
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-auto flex w-full max-w-md items-center gap-3 rounded-xl border border-subtle bg-elevated px-4 py-2 shadow-2xl"
      >
        <p className="min-w-0 flex-1 text-sm text-secondary">
          <span className="font-semibold text-primary">“{item.title}”</span> foi para a lixeira.
        </p>
        <button
          type="button"
          onClick={onUndo}
          disabled={busy}
          className={`min-h-11 shrink-0 rounded-lg px-3 text-sm font-semibold text-accent-pri hover:bg-surface disabled:opacity-50 ${focusRing}`}
        >
          {busy ? 'Voltando…' : 'Desfazer'}
        </button>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Fechar aviso"
          className={`flex min-h-11 min-w-9 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface hover:text-primary ${focusRing}`}
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
    </div>
  )
}
