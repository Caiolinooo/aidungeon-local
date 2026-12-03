import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { api, request } from '../api.js'
import PublicWorldSetup from '../components/PublicWorldSetup.jsx'

const inputCls =
  'w-full rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-600'

// Capa: o catálogo público não traz imagem, então a cor vem do primeiro gênero.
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
  outros: 'from-zinc-700 to-zinc-950',
}

const RATING_LABEL = { Everyone: 'Livre', Teen: 'Adolescente' }

function ratingLabel(rating) {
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

function Cover({ world, className = 'h-24' }) {
  const letter = (world.title.match(/[\p{L}\p{N}]/u) || ['?'])[0].toUpperCase()
  return (
    <div className={`relative bg-gradient-to-br ${TINT[world.genres[0]] || TINT.outros} ${className}`}>
      <span aria-hidden="true" className="absolute bottom-1 left-3 text-5xl font-black leading-none text-white/20">
        {letter}
      </span>
      {world.rating && (
        <span className="absolute right-2 top-2 rounded-full bg-black/50 px-2 py-0.5 text-xs text-zinc-200">
          {ratingLabel(world.rating)}
        </span>
      )}
    </div>
  )
}

function WorldDialog({ world, labels, onClose, onGenre }) {
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const onKey = (event) => { if (event.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  async function importPremise(generate) {
    setBusy(true)
    setError('')
    try {
      const scenario = generate
        ? await request('/scenarios/world/generate', {
          method: 'POST',
          body: { title: world.title, description: world.description, source: world.url },
        })
        : await api.createScenario({
          title: world.title,
          description: [world.description, world.url].filter(Boolean).join('\n\n'),
          plot_essentials: world.description,
          tags: ['Voyage'],
        })
      navigate('/scenarios/' + scenario.id + '/edit')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/70 p-0 sm:items-center sm:p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={world.title}
        data-testid="voyage-world-dialog"
        className="flex max-h-[92vh] w-full max-w-2xl flex-col overflow-hidden rounded-t-2xl border border-zinc-800 bg-zinc-900 text-zinc-100 sm:rounded-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <Cover world={world} className="h-28 shrink-0" />
        <div className="flex flex-col gap-3 overflow-y-auto p-5">
          <div className="flex items-start justify-between gap-3">
            <h2 className="text-xl font-bold">{world.title}</h2>
            <button onClick={onClose} aria-label="Fechar" className="rounded-lg px-2 text-xl text-zinc-400 hover:text-zinc-100">×</button>
          </div>
          <div className="flex flex-wrap gap-1">
            {world.genres.map((genre) => (
              <button
                key={genre}
                onClick={() => onGenre(genre)}
                className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-300 hover:border-emerald-600 hover:text-emerald-300"
              >
                {labels[genre] || genre}
              </button>
            ))}
          </div>
          <p className="whitespace-pre-line text-sm text-zinc-300">
            {world.description || 'Este mundo não tem sinopse pública.'}
          </p>
          <p className="text-xs text-zinc-500">
            O catálogo público mostra só o começo da sinopse. O mundo completo fica no Voyage.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              disabled={busy}
              onClick={() => importPremise(true)}
              className="rounded-lg bg-emerald-600 px-3 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              {busy ? 'Aguarde…' : 'Gerar mundo jogável'}
            </button>
            <button
              disabled={busy}
              onClick={() => importPremise(false)}
              className="rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:border-emerald-600 disabled:opacity-50"
            >
              Importar premissa
            </button>
            <a
              href={world.url}
              target="_blank"
              rel="noreferrer"
              className="rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:border-emerald-600"
            >
              Abrir no Voyage ↗
            </a>
          </div>
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          <PublicWorldSetup world={world} />
        </div>
      </div>
    </div>
  )
}

export default function VoyageWorlds() {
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
    request('/publications/voyage/search?' + query, { signal: controller.signal })
      .then((result) => { setData(result); setError(''); setLoading(false) })
      .catch((err) => {
        if (err.name === 'AbortError') return
        setError(err.message)
        setLoading(false)
      })
    return () => controller.abort()
  }, [q, genre, rating, sort, page, all, tick])

  useEffect(() => { top.current?.scrollTo({ top: 0 }) }, [page])

  // Enquanto o índice está sendo lido, a página se atualiza sozinha.
  const refreshing = Boolean(data?.index.refreshing)
  useEffect(() => {
    if (!refreshing) return undefined
    const timer = setTimeout(() => setTick((value) => value + 1), 2500)
    return () => clearTimeout(timer)
  }, [refreshing, data])

  async function refresh() {
    try {
      await request('/publications/voyage/refresh', { method: 'POST' })
      setTick((value) => value + 1)
    } catch (err) { setError(err.message) }
  }

  const index = data?.index
  const labels = Object.fromEntries((data?.genres || []).map((row) => [row.id, row.label]))
  const filtered = Boolean(q || genre || rating)
  const chip = (active) =>
    `rounded-full border px-3 py-1 text-sm ${active
      ? 'border-emerald-500 bg-emerald-600 text-white'
      : 'border-zinc-700 text-zinc-300 hover:border-emerald-600'}`

  return (
    <div ref={top} className="mx-auto flex h-full max-w-6xl flex-col gap-4 overflow-y-auto px-4 py-8 text-zinc-100">
      <div>
        <Link to="/catalog" className="text-sm text-emerald-400 hover:underline">← Catálogo</Link>
        <h1 className="mt-2 text-2xl font-bold">Mundos do Voyage</h1>
        <p className="text-sm text-zinc-500" data-testid="voyage-index-status">
          {index?.count
            ? `${index.count.toLocaleString('pt-BR')} mundos do catálogo público`
            : 'Catálogo público do Voyage'}
          {index?.updated_at && !refreshing && ` · atualizado ${ago(index.updated_at)}`}
          {refreshing && ` · lendo o catálogo, página ${index.page}…`}
          {index && !refreshing && (
            <button onClick={refresh} className="ml-2 text-emerald-400 hover:underline">Atualizar</button>
          )}
        </p>
      </div>

      <div className="grid gap-2 rounded-xl border border-zinc-800 bg-zinc-900 p-4 sm:grid-cols-[1fr_11rem_11rem]">
        <input
          type="search"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Buscar título ou sinopse (em inglês)"
          aria-label="Buscar mundos"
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
          Incluir mundos sem sinopse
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
          <p className="mt-2 text-xs text-zinc-500">
            O Voyage não publica gêneros: estes são deduzidos do título e da sinopse, e um mundo pode aparecer em mais de um.
          </p>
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
            ? 'Lendo o catálogo pela primeira vez. Os mundos aparecem aqui em instantes.'
            : `${data.total.toLocaleString('pt-BR')} ${data.total === 1 ? 'mundo' : 'mundos'}${filtered ? ' para esta busca' : ''}`}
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
        {(data?.worlds || []).map((world) => (
          <li key={world.url} className="flex flex-col overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900 hover:border-emerald-700">
            <button className="flex flex-1 flex-col text-left" onClick={() => setOpen(world)}>
              <Cover world={world} className="h-24 w-full" />
              <span className="block p-3">
                <span className="line-clamp-2 block font-semibold">{world.title}</span>
                <span className="mt-1 line-clamp-4 block text-sm text-zinc-400">
                  {world.description || 'Sem sinopse pública.'}
                </span>
              </span>
            </button>
            <div className="flex flex-wrap gap-1 px-3 pb-3">
              {world.genres.map((id) => (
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
          Nenhum mundo encontrado. Tente outra palavra (em inglês) ou tire um filtro.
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

      {open && (
        <WorldDialog
          world={open}
          labels={labels}
          onClose={() => setOpen(null)}
          onGenre={(id) => { setOpen(null); change({ genre: id }) }}
        />
      )}
    </div>
  )
}
