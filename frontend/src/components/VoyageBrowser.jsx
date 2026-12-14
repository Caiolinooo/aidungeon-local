import { useEffect, useId, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { X } from 'lucide-react'

import { request } from '../api.js'
import { useDialog } from '../hooks/useDialog.js'

export const inputCls =
  'w-full rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-600'

// Capa: o catálogo público não traz imagem, então a cor vem do primeiro gênero
// (mundos) ou da primeira categoria (mods).
const TINT = {
  fantasia: 'from-violet-900 to-indigo-950',
  'ficcao-cientifica': 'from-sky-900 to-slate-950',
  cyberpunk: 'from-fuchsia-900 to-cyan-950',
  terror: 'from-red-950 to-zinc-950',
  'pos-apocaliptico': 'from-amber-900 to-stone-950',
  romance: 'from-rose-900 to-pink-950',
  misterio: 'from-slate-700 to-zinc-950',
  historico: 'from-yellow-900 to-stone-950',
  anime: 'from-pink-800 to-violet-950',
  'super-herois': 'from-blue-900 to-red-950',
  sobrevivencia: 'from-green-900 to-stone-950',
  vida: 'from-teal-900 to-emerald-950',
  guerra: 'from-stone-700 to-red-950',
  intriga: 'from-purple-900 to-stone-950',
  faroeste: 'from-orange-900 to-stone-950',
  piratas: 'from-cyan-900 to-blue-950',
  comedia: 'from-lime-800 to-teal-950',
  narrador: 'from-indigo-900 to-slate-950',
  npcs: 'from-rose-900 to-stone-950',
  combate: 'from-red-900 to-stone-950',
  progressao: 'from-amber-800 to-stone-950',
  magia: 'from-violet-800 to-fuchsia-950',
  economia: 'from-yellow-800 to-emerald-950',
  nomes: 'from-sky-800 to-indigo-950',
  mundo: 'from-emerald-900 to-slate-950',
  outros: 'from-zinc-700 to-zinc-950',
}

const RATING_LABEL = { Everyone: 'Livre', Teen: 'Adolescente' }

export function ratingLabel(rating) {
  return RATING_LABEL[rating] || rating
}

function ago(stamp) {
  const then = Date.parse(stamp || '')
  if (!then) return ''
  const minutes = Math.max(0, Math.round((Date.now() - then) / 60000))
  if (minutes < 2) return 'agora há pouco'
  if (minutes < 90) return `há ${minutes} min`
  const hours = Math.round(minutes / 60)
  return hours < 36 ? `há ${hours} h` : `há ${Math.round(hours / 24)} dias`
}

export function Cover({ item, className = 'h-24' }) {
  const letter = (item.title.match(/[\p{L}\p{N}]/u) || ['?'])[0].toUpperCase()
  const tint = TINT[(item.genres || [])[0]] || TINT.outros
  return (
    <div className={`relative bg-gradient-to-br ${tint} ${className}`}>
      <span aria-hidden="true" className="absolute bottom-1 left-3 text-5xl font-black leading-none text-white/20">
        {letter}
      </span>
      {item.rating && (
        <span className="absolute right-2 top-2 rounded-full bg-black/50 px-2 py-0.5 text-xs text-zinc-200">
          {ratingLabel(item.rating)}
        </span>
      )}
    </div>
  )
}

/**
 * Moldura dos diálogos de detalhe, com a capa no topo: mesma cara do Modal do
 * jogo (fundo desfocado, folha no celular), fecha no Esc e no clique fora,
 * prende o foco e o devolve a quem abriu. `footer` fica fixo abaixo da rolagem.
 */
export function DetailDialog({ item, label, onClose, children, testId, footer }) {
  const titleId = useId()
  const dialogRef = useDialog(true, onClose)
  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-0 backdrop-blur-sm animate-fade-in sm:items-center sm:p-4"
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
        aria-labelledby={titleId}
        tabIndex={-1}
        data-testid={testId}
        className="modal-panel flex max-h-[min(92dvh,var(--app-height,92dvh))] w-full animate-modal-in flex-col overflow-hidden rounded-t-2xl border border-subtle bg-elevated text-primary shadow-2xl outline-none sm:max-w-2xl sm:rounded-2xl"
      >
        <div className="relative shrink-0">
          {item && <Cover item={item} className="h-24 sm:h-28" />}
          <div className="flex items-center justify-between gap-2 border-b border-subtle py-2 pl-5 pr-2 sm:pr-3">
            <h2 id={titleId} className="min-w-0 text-base font-semibold tracking-wide text-primary sm:text-lg">{label}</h2>
            <button
              type="button"
              onClick={onClose}
              aria-label="Fechar"
              data-dialog-chrome=""
              className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-lg text-secondary transition hover:bg-surface hover:text-primary"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </button>
          </div>
        </div>
        <div className={`flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto overscroll-contain px-5 py-4 ${footer ? '' : 'pb-[max(1rem,env(safe-area-inset-bottom))] sm:pb-4'}`}>
          {children}
        </div>
        {footer && (
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-subtle px-5 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3 sm:pb-3">
            {footer}
          </div>
        )}
      </div>
    </div>
  )
}

/**
 * Busca numa listagem pública do Voyage indexada pelo servidor.
 * `base` é a rota (`/publications/voyage` ou `/mods/voyage`); `texts` traz as
 * palavras da página; `renderDialog(item, { labels, close, pickGroup })` desenha
 * o detalhe do item clicado.
 */
export default function VoyageBrowser({ base, texts, renderDialog }) {
  const [params, setParams] = useSearchParams()
  const q = params.get('q') || ''
  const genre = params.get('genre') || ''
  const rating = params.get('rating') || ''
  const sort = params.get('sort') || ''
  const all = params.get('all') === '1'
  const page = Math.max(1, Number(params.get('page')) || 1)

  const [draft, setDraft] = useState(q)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [tick, setTick] = useState(0)
  const [open, setOpen] = useState(null)
  const top = useRef(null)

  function change(patch) {
    // Parte do endereço atual: a busca digitada chega com atraso e não pode
    // desfazer um filtro clicado nesse intervalo.
    setParams((current) => {
      const next = new URLSearchParams(current)
      if (!('page' in patch)) next.delete('page')
      for (const [key, value] of Object.entries(patch)) {
        if (value) next.set(key, String(value))
        else next.delete(key)
      }
      return next
    }, { replace: true })
  }

  // O campo de busca aplica sozinho, um instante depois de parar de digitar.
  useEffect(() => {
    if (draft.trim() === q) return undefined
    const timer = setTimeout(() => change({ q: draft.trim() }), 350)
    return () => clearTimeout(timer)
  }, [draft])

  useEffect(() => {
    const controller = new AbortController()
    const query = new URLSearchParams({ q, genre, rating, sort, page: String(page), described: all ? 'false' : 'true' })
    setLoading(true)
    request(`${base}/search?${query}`, { signal: controller.signal })
      .then((result) => { setData(result); setError(''); setLoading(false) })
      .catch((err) => {
        if (err.name === 'AbortError') return
        setError(err.message)
        setLoading(false)
      })
    return () => controller.abort()
  }, [base, q, genre, rating, sort, page, all, tick])

  useEffect(() => { top.current?.scrollIntoView({ block: 'start' }) }, [page])

  // Enquanto o índice está sendo lido, a página se atualiza sozinha.
  const refreshing = Boolean(data?.index.refreshing)
  useEffect(() => {
    if (!refreshing) return undefined
    const timer = setTimeout(() => setTick((value) => value + 1), 2500)
    return () => clearTimeout(timer)
  }, [refreshing, data])

  async function refresh() {
    try {
      await request(`${base}/refresh`, { method: 'POST' })
      setTick((value) => value + 1)
    } catch (err) { setError(err.message) }
  }

  const index = data?.index
  const labels = Object.fromEntries((data?.genres || []).map((row) => [row.id, row.label]))
  const filtered = Boolean(q || genre || rating)
  const [one, many] = texts.unit
  const chip = (active) =>
    `rounded-full border px-3 py-1 text-sm ${active
      ? 'border-emerald-500 bg-emerald-600 text-white'
      : 'border-zinc-700 text-zinc-300 hover:border-emerald-600'}`

  return (
    <div ref={top} className="flex flex-col gap-4">
      <p className="text-sm text-zinc-500" data-testid="voyage-index-status">
        {index?.count
          ? `${index.count.toLocaleString('pt-BR')} ${many} do catálogo público do Voyage`
          : 'Catálogo público do Voyage'}
        {index?.updated_at && !refreshing && ` · atualizado ${ago(index.updated_at)}`}
        {refreshing && ` · lendo o catálogo, página ${index.page}…`}
        {index && !refreshing && (
          <button onClick={refresh} className="ml-2 text-emerald-400 hover:underline">Atualizar</button>
        )}
      </p>

      <div className="grid gap-2 rounded-xl border border-zinc-800 bg-zinc-900 p-4 sm:grid-cols-[1fr_11rem_11rem]">
        <input
          type="search"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Buscar título ou sinopse (em inglês)"
          aria-label={`Buscar ${many}`}
          data-testid="voyage-search"
          className={inputCls}
        />
        <select
          value={rating}
          onChange={(event) => change({ rating: event.target.value })}
          aria-label="Classificação"
          className={inputCls}
        >
          <option value="">Todas as classificações</option>
          {(data?.ratings || []).map((row) => (
            <option key={row.id} value={row.id}>{ratingLabel(row.id)} ({row.count})</option>
          ))}
          {rating && !(data?.ratings || []).some((row) => row.id === rating) && (
            <option value={rating}>{ratingLabel(rating)}</option>
          )}
        </select>
        <select
          value={sort}
          onChange={(event) => change({ sort: event.target.value })}
          aria-label="Ordenação"
          className={inputCls}
        >
          <option value="">{q ? 'Mais relevantes' : 'Ordem alfabética'}</option>
          {q && <option value="title">Ordem alfabética</option>}
        </select>
        <label className="flex items-center gap-2 text-sm text-zinc-400 sm:col-span-3">
          <input type="checkbox" checked={all} onChange={(event) => change({ all: event.target.checked ? '1' : '' })} />
          Incluir {many} sem sinopse
        </label>
      </div>

      {data && (
        <div>
          <div className="flex flex-wrap gap-2" data-testid="voyage-genres">
            <button className={chip(!genre)} onClick={() => change({ genre: '' })}>
              Todos <span className="opacity-70">{data.genres_total}</span>
            </button>
            {data.genres.map((row) => (
              <button
                key={row.id}
                className={chip(genre === row.id)}
                aria-pressed={genre === row.id}
                onClick={() => change({ genre: genre === row.id ? '' : row.id })}
              >
                {row.label} <span className="opacity-70">{row.count}</span>
              </button>
            ))}
          </div>
          <p className="mt-2 text-xs text-zinc-500">{texts.groupNote}</p>
        </div>
      )}

      {error && <p role="alert" className="rounded-lg border border-red-900 bg-red-950/40 p-3 text-sm text-red-300">{error}</p>}
      {index?.error && !refreshing && (
        <p role="alert" className="rounded-lg border border-amber-900 bg-amber-950/30 p-3 text-sm text-amber-200">
          {index.error} {index.count ? 'Mostrando a última leitura salva.' : ''}
        </p>
      )}

      {data && (
        <p className="text-sm text-zinc-400" role="status">
          {data.total === 0 && refreshing && !index.count
            ? 'Lendo o catálogo pela primeira vez. Os resultados aparecem aqui em instantes.'
            : `${data.total.toLocaleString('pt-BR')} ${data.total === 1 ? one : many}${filtered ? ' para esta busca' : ''}`}
          {filtered && (
            <button
              className="ml-3 text-emerald-400 hover:underline"
              onClick={() => { setDraft(''); change({ q: '', genre: '', rating: '', sort: '' }) }}
            >
              Limpar filtros
            </button>
          )}
        </p>
      )}
      {!data && loading && <p role="status" className="text-sm text-zinc-400">Carregando…</p>}

      <ul className={`grid gap-4 sm:grid-cols-2 lg:grid-cols-3 ${loading ? 'opacity-60' : ''}`} data-testid="voyage-results">
        {(data?.worlds || []).map((item) => (
          <li key={item.url} className="flex flex-col overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900 hover:border-emerald-700">
            <button className="flex flex-1 flex-col text-left" onClick={() => setOpen(item)}>
              <Cover item={item} className="h-24 w-full" />
              <span className="block p-3">
                <span className="line-clamp-2 block font-semibold">{item.title}</span>
                <span className="mt-1 line-clamp-4 block text-sm text-zinc-400">
                  {item.description || 'Sem sinopse pública.'}
                </span>
              </span>
            </button>
            <div className="flex flex-wrap gap-1 px-3 pb-3">
              {item.genres.map((id) => (
                <button
                  key={id}
                  onClick={() => change({ genre: id })}
                  className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-400 hover:border-emerald-600 hover:text-emerald-300"
                >
                  {labels[id] || id}
                </button>
              ))}
            </div>
          </li>
        ))}
      </ul>

      {data && data.total === 0 && !refreshing && (
        <p className="rounded-xl border border-zinc-800 p-6 text-center text-sm text-zinc-400">
          Nada encontrado. Tente outra palavra (em inglês) ou tire um filtro.
        </p>
      )}

      {data && data.pages > 1 && (
        <nav className="flex items-center justify-center gap-4 pb-4 text-sm" aria-label="Páginas">
          <button
            disabled={data.page <= 1}
            onClick={() => change({ page: data.page - 1 })}
            className="rounded-lg border border-zinc-700 px-3 py-1.5 hover:border-emerald-600 disabled:opacity-40"
          >
            Anterior
          </button>
          <span className="text-zinc-400">Página {data.page} de {data.pages}</span>
          <button
            disabled={data.page >= data.pages}
            onClick={() => change({ page: data.page + 1 })}
            className="rounded-lg border border-zinc-700 px-3 py-1.5 hover:border-emerald-600 disabled:opacity-40"
          >
            Próxima
          </button>
        </nav>
      )}

      {open && renderDialog(open, {
        labels,
        close: () => setOpen(null),
        pickGroup: (id) => { setOpen(null); change({ genre: id }) },
      })}
    </div>
  )
}
