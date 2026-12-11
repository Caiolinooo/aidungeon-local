import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Bookmark } from 'lucide-react'

import { api } from '../api.js'
import { useNpcVoices } from '../hooks/useNpcVoices.js'
import CharacterCatalog from '../components/drawer/CharacterCatalog.jsx'
import {
  deletePublication,
  getPublication,
  getPublicationVersion,
  likePublication,
  listPublications,
  patchPublication,
  publishPublication,
  remixPublication,
  setBookmark,
  unlikePublication,
} from '../api/publications.js'
import { setFollow } from '../api/community.js'
import CatalogCard from '../components/catalog/CatalogCard.jsx'
import PublicationAnalytics from '../components/catalog/PublicationAnalytics.jsx'
import PublicationControls, { controlsFrom } from '../components/catalog/PublicationControls.jsx'
import PublicationFeedback from '../components/catalog/PublicationFeedback.jsx'
import {
  EMPTY_FILTERS, RATINGS, SORTS, activeFilterCount, controlsPatch, listParams, parseTags,
  profilePath, publicationPath, ratingLabel, ratingText, timeAgo, toggleTag, visibilityLabel,
} from '../components/catalog/catalogView.js'
import NotificationBell from '../components/NotificationBell.jsx'
import VoyageStudioCatalog from '../components/VoyageStudioCatalog.jsx'
import VoyageFileImport from '../components/VoyageFileImport.jsx'
import PublicationPlayModal from '../components/PublicationPlayModal.jsx'
import { useToast } from '../components/Toast.jsx'

const inputCls =
  'w-full rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-600'

const chipCls = (on) =>
  `min-h-9 rounded-full border px-3 py-1 text-xs ${on ? 'border-emerald-600 text-emerald-300' : 'border-zinc-700 text-zinc-400 hover:border-zinc-500'}`

const TABS = [
  { id: 'sobre', label: 'Sobre' },
  { id: 'avaliacoes', label: 'Avaliações' },
  { id: 'numeros', label: 'Números', authorOnly: true },
]

// Fileira horizontal de cartões (Novidades, Seguindo).
function Row({ title, hint, items, onOpen, onAuthor, testid }) {
  if (!items?.length) return null
  return (
    <section data-testid={testid}>
      <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-zinc-500">
        {title} {hint && <span className="font-normal normal-case text-zinc-600">· {hint}</span>}
      </h2>
      <ul className="flex snap-x gap-3 overflow-x-auto pb-2">
        {items.map((item) => (
          <li key={item.id} className="w-56 shrink-0 snap-start">
            <CatalogCard
              item={item}
              compact
              note={`v${item.latest_version} ${timeAgo(item.updated_at)}`}
              onOpen={() => onOpen(item.id)}
              onAuthor={onAuthor}
            />
          </li>
        ))}
      </ul>
    </section>
  )
}

function kindLabel(kind) {
  return kind === 'adventure' ? 'Aventura' : 'Scenario'
}

const RULES_LABEL = { d20: 'Regras d20', d100: 'Regras d100' }

function Chips({ label, rows }) {
  if (!rows?.length) return null
  return (
    <div className="flex flex-wrap items-center gap-1">
      <span className="text-xs text-zinc-500">{label}:</span>
      {rows.map((row) => (
        <span key={row} className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-300">{row}</span>
      ))}
    </div>
  )
}

function WorldSummary({ summary }) {
  if (!summary) return null
  const counts = [
    summary.places ? `${summary.places} locais` : '',
    summary.powers ? `${summary.powers} poderes` : '',
    summary.items ? `${summary.items} itens` : '',
    summary.encounters ? `${summary.encounters} encontros` : '',
    summary.quests ? `${summary.quests} missões` : '',
    summary.arcs ? `${summary.arcs} arcos secretos` : '',
    summary.triggers ? `${summary.triggers} gatilhos` : '',
  ].filter(Boolean)
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-emerald-900/60 bg-emerald-950/20 p-3" data-testid="catalog-world">
      <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-emerald-300">
        Mundo jogável
        {summary.rules && <span className="text-xs font-normal text-zinc-400">{RULES_LABEL[summary.rules]}</span>}
        {summary.permadeath && <span className="text-xs font-normal text-red-300">morte permanente</span>}
      </div>
      {counts.length > 0 && <p className="text-xs text-zinc-400">{counts.join(' · ')}</p>}
      {summary.premade?.length > 0 && (
        <div className="flex flex-col gap-1">
          <span className="text-xs text-zinc-500">Personagens prontos:</span>
          {summary.premade.map((row) => (
            <p key={row.name} className="text-xs text-zinc-300">
              <span className="font-medium">{row.name}</span>
              {row.description ? <span className="text-zinc-500"> — {row.description}</span> : null}
            </p>
          ))}
        </div>
      )}
      <Chips label="Classes" rows={summary.classes} />
      <Chips label="Criaturas" rows={summary.creatures} />
      <Chips label="Regiões" rows={summary.regions} />
      <Chips label="Reinos" rows={summary.realms} />
      <Chips label="Facções" rows={summary.factions} />
      <Chips label="Modos" rows={summary.modes} />
      <Chips label="Mods" rows={summary.mods} />
    </div>
  )
}

export default function Catalog({ onPlay, onRemix }) {
  const navigate = useNavigate()
  const [playTarget, setPlayTarget] = useState(null)
  const toast = useToast()
  const notify = (message) => {
    if (typeof toast === 'function') toast(message)
  }
  const [me, setMe] = useState(null)
  const { options: voiceOptions } = useNpcVoices(me?.user)
  const [params, setParams] = useSearchParams()
  const [draftQ, setDraftQ] = useState('')
  const [draftTag, setDraftTag] = useState('')
  const [filters, setFilters] = useState(() => ({
    ...EMPTY_FILTERS, author: params.get('author') || '',
  }))
  const [worldsOnly, setWorldsOnly] = useState(false)
  const [items, setItems] = useState(null)
  const [news, setNews] = useState([])
  const [followed, setFollowed] = useState([])
  const [detail, setDetail] = useState(null)
  const [tab, setTab] = useState('sobre')
  const [controls, setControls] = useState(null)
  const [busy, setBusy] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [remixNote, setRemixNote] = useState(null)
  const [publishForm, setPublishForm] = useState({
    kind: 'scenario',
    source_id: '',
    cover_image: '',
  })
  const setFilter = (patch) => setFilters((current) => ({ ...current, ...patch }))

  const load = useCallback(async () => {
    const list = await listPublications(listParams(filters))
    setItems(list)
    return list
  }, [filters])

  // Fileiras do topo: versões novas no servidor e dos autores que eu sigo.
  const loadRows = useCallback(async () => {
    const [revised, mine] = await Promise.all([
      listPublications({ sort: 'updated', revised: true, limit: 8 }),
      listPublications({ sort: 'updated', following: true, limit: 8 }),
    ])
    setNews(revised)
    setFollowed(mine)
  }, [])

  useEffect(() => {
    loadRows().catch(() => {})
  }, [loadRows])

  useEffect(() => {
    let cancel = false
    api.checkAuth()
      .then((session) => {
        if (!cancel) setMe(session)
      })
      .catch(() => {
        if (!cancel) setMe(null)
      })
    return () => {
      cancel = true
    }
  }, [])

  useEffect(() => {
    let cancel = false
    load()
      .catch((error) => {
        if (cancel) return
        notify(error.message)
        setItems([])
      })
    return () => {
      cancel = true
    }
  }, [load]) // eslint-disable-line react-hooks/exhaustive-deps

  async function openPublication(id, version) {
    setBusy(true)
    setRemixNote(null)
    try {
      const next = version == null
        ? await getPublication(id)
        : await getPublicationVersion(id, version)
      setDetail(next)
      setControls(controlsFrom(next))
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  // /catalog?pub=<id>[&tab=avaliacoes]: link direto (é o link do "só pelo link").
  const linkedId = params.get('pub') || ''
  useEffect(() => {
    if (!linkedId) return
    const wanted = params.get('tab')
    setTab(TABS.some((row) => row.id === wanted) ? wanted : 'sobre')
    openPublication(linkedId)
  }, [linkedId]) // eslint-disable-line react-hooks/exhaustive-deps

  function selectPublication(id) {
    setTab('sobre')
    setParams({ pub: id }, { replace: true })
    if (id === linkedId) openPublication(id)
  }

  function applySearch(event) {
    event.preventDefault()
    const added = parseTags(draftTag)
    setFilter({
      q: draftQ.trim(),
      tags: added.reduce((list, tag) => (
        list.some((item) => item.toLowerCase() === tag.toLowerCase()) ? list : [...list, tag]
      ), filters.tags),
    })
    setDraftTag('')
  }

  function applyTag(next) {
    setFilter({ tags: toggleTag(filters.tags, next) })
  }

  function applyAuthor(name) {
    setFilter({ author: name })
  }

  function clearFilters() {
    setDraftQ('')
    setDraftTag('')
    setFilters({ ...EMPTY_FILTERS, sort: filters.sort })
  }

  function patchLocal(id, patch) {
    const apply = (list) => (list || []).map((item) => (item.id === id ? { ...item, ...patch } : item))
    setItems(apply)
    setNews(apply)
    setFollowed(apply)
    setDetail((current) => (current && current.id === id ? { ...current, ...patch } : current))
  }

  async function toggleBookmark(pub) {
    setBusy(true)
    try {
      const result = await setBookmark(pub.id, !pub.bookmarked)
      patchLocal(pub.id, { bookmarked: result.bookmarked })
      notify(result.bookmarked ? 'Salvo em «Salvos».' : 'Removido dos salvos.')
      if (filters.bookmarked) await load()
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  async function toggleFollow(pub) {
    setBusy(true)
    try {
      const result = await setFollow(pub.owner, !pub.following)
      const apply = (list) => (list || []).map((item) => (
        item.owner === pub.owner ? { ...item, following: result.following } : item))
      setItems(apply)
      setDetail((current) => (current ? { ...current, following: result.following } : current))
      await loadRows()
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  async function saveControls() {
    const changes = controlsPatch(detail, controls)
    if (!Object.keys(changes).length) return
    setBusy(true)
    try {
      const next = await patchPublication(detail.id, changes)
      setDetail((current) => ({ ...current, ...next, snapshot: current.snapshot }))
      setControls(controlsFrom(next))
      await load()
      await loadRows()
      notify('Publicação atualizada.')
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  async function copyLink(pub) {
    const url = `${window.location.origin}${publicationPath(pub.id)}`
    try {
      await navigator.clipboard.writeText(url)
      notify('Link copiado.')
    } catch {
      notify(url)
    }
  }

  async function toggleLike(pub) {
    setBusy(true)
    try {
      const result = pub.liked
        ? await unlikePublication(pub.id)
        : await likePublication(pub.id)
      patchLocal(pub.id, { liked: result.liked, like_count: result.likes })
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  async function remix(pub) {
    const version = pub.selected_version || pub.latest_version
    setBusy(true)
    try {
      const created = await remixPublication(pub.id, version)
      const payload = {
        publicationId: pub.id,
        version: created.parent_version,
        scenarioId: created.scenario_id,
        title: created.title,
        scenario: created.scenario,
      }
      if (typeof onRemix === 'function') onRemix(payload)
      else navigate(`/scenarios/${created.scenario_id}/edit`)
      notify(`Remix v${created.parent_version}: ${created.title}`)
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  function play(pub) {
    if (typeof onPlay === 'function') {
      onPlay({ publicationId: pub.id, version: pub.selected_version, title: pub.title })
    } else {
      setPlayTarget(pub)
    }
  }

  async function remove(pub) {
    setBusy(true)
    try {
      await deletePublication(pub.id)
      setDetail(null)
      setRemoving(false)
      setRemixNote(null)
      setParams({}, { replace: true })
      await load()
      await loadRows()
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  async function publish(event) {
    event.preventDefault()
    setBusy(true)
    try {
      const created = await publishPublication(publishForm)
      setPublishForm({ kind: 'scenario', source_id: '', cover_image: '' })
      await load()
      selectPublication(created.id)
      notify(created.created ? 'Publicado' : 'Essa versão já estava publicada')
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  const canDelete = Boolean(
    detail && me && (me.admin || me.user === detail.owner),
  )
  const canEdit = Boolean(detail?.can_edit)
  const dirty = Boolean(detail && controls && Object.keys(controlsPatch(detail, controls)).length)
  const filterCount = activeFilterCount(filters)
  const snapshot = detail?.snapshot
  const shown = (items || []).filter((item) => !worldsOnly || item.has_world)
  const activeHooks = snapshot
    ? Object.entries(snapshot.scripts || {}).filter(([, text]) => String(text || '').trim())
    : []

  return (
    <div className="mx-auto flex h-full max-w-6xl flex-col gap-4 overflow-y-auto px-4 py-8 text-zinc-100">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <Link to="/" className="text-sm text-emerald-400 hover:underline">← Aventuras</Link>
          <h1 className="mt-2 text-2xl font-bold">Catálogo</h1>
          <p className="text-sm text-zinc-500">
            Seus personagens e as versões publicadas de cenários e aventuras.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {me?.user && (
            <Link
              to={profilePath(me.user)}
              data-testid="catalog-my-profile"
              className="rounded-lg border border-zinc-700 px-3 py-2 text-sm text-zinc-200 hover:bg-zinc-800"
            >
              Meu perfil
            </Link>
          )}
          <NotificationBell />
        </div>
      </div>

      {me?.user && <CharacterCatalog key={me.user} voiceOptions={voiceOptions} />}
      <Link
        to="/catalog/voyage"
        data-testid="catalog-voyage-link"
        className="flex items-center justify-between gap-4 rounded-xl border border-zinc-800 bg-zinc-900 p-4 hover:border-emerald-700"
      >
        <span>
          <span className="block font-semibold">Mundos do Voyage</span>
          <span className="block text-sm text-zinc-400">
            Pesquise o catálogo público por texto e gênero e traga a premissa para cá.
          </span>
        </span>
        <span className="shrink-0 text-emerald-400">Pesquisar →</span>
      </Link>
      <Link
        to="/catalog/mods"
        data-testid="catalog-mods-link"
        className="flex items-center justify-between gap-4 rounded-xl border border-zinc-800 bg-zinc-900 p-4 hover:border-emerald-700"
      >
        <span>
          <span className="block font-semibold">Mods</span>
          <span className="block text-sm text-zinc-400">
            Regras e comportamentos para ligar a um mundo ou instalar numa aventura.
          </span>
        </span>
        <span className="shrink-0 text-emerald-400">Abrir →</span>
      </Link>
      <VoyageStudioCatalog />
      <VoyageFileImport />

      <Row
        testid="catalog-news"
        title="Novidades"
        hint="versões novas no servidor"
        items={news}
        onOpen={selectPublication}
        onAuthor={applyAuthor}
      />
      <Row
        testid="catalog-following"
        title="Seguindo"
        hint="dos autores que você segue"
        items={followed}
        onOpen={selectPublication}
        onAuthor={applyAuthor}
      />

      <form onSubmit={applySearch} className="flex flex-col gap-3 rounded-xl border border-zinc-800 bg-zinc-900 p-4">
        <div className="grid gap-2 sm:grid-cols-[1fr_11rem_auto]">
          <input
            value={draftQ}
            onChange={(event) => setDraftQ(event.target.value)}
            placeholder='Buscar — use "aspas" para a frase exata'
            aria-label="Buscar"
            data-testid="catalog-search"
            className={inputCls}
          />
          <input
            value={draftTag}
            onChange={(event) => setDraftTag(event.target.value)}
            placeholder="Tags (vírgula)"
            aria-label="Tags"
            data-testid="catalog-tag"
            className={inputCls}
          />
          <button
            type="submit"
            className="rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-600"
          >
            Filtrar
          </button>
        </div>
        <div className="grid gap-2 sm:grid-cols-[12rem_12rem_1fr]">
          <select
            value={filters.sort}
            onChange={(event) => setFilter({ sort: event.target.value })}
            aria-label="Ordenação"
            data-testid="catalog-sort"
            className={inputCls}
          >
            {SORTS.map((row) => <option key={row.value} value={row.value}>{row.label}</option>)}
          </select>
          <select
            value={filters.maxRating}
            onChange={(event) => setFilter({ maxRating: event.target.value })}
            aria-label="Classificação"
            data-testid="catalog-rating"
            className={inputCls}
          >
            <option value="">Qualquer classificação</option>
            {RATINGS.slice(0, -1).map((row) => (
              <option key={row.value} value={row.value}>{row.value === 'livre' ? 'Só livre' : `Até ${row.label}`}</option>
            ))}
          </select>
          <div className="flex flex-wrap items-center gap-1">
            <button type="button" data-testid="catalog-all" onClick={() => setWorldsOnly(false)} className={chipCls(!worldsOnly)}>Tudo</button>
            <button type="button" data-testid="catalog-worlds" onClick={() => setWorldsOnly(true)} className={chipCls(worldsOnly)}>Mundos</button>
            <button type="button" data-testid="catalog-mods" aria-pressed={filters.mods} onClick={() => setFilter({ mods: !filters.mods })} className={chipCls(filters.mods)}>Com mods</button>
            <button type="button" data-testid="catalog-saved" aria-pressed={filters.bookmarked} onClick={() => setFilter({ bookmarked: !filters.bookmarked })} className={chipCls(filters.bookmarked)}>Salvos</button>
            <button type="button" data-testid="catalog-followed" aria-pressed={filters.following} onClick={() => setFilter({ following: !filters.following })} className={chipCls(filters.following)}>Seguindo</button>
          </div>
        </div>
        {filterCount > 0 && (
          <div className="flex flex-wrap items-center gap-1 text-xs" data-testid="catalog-active-filters">
            {filters.q && (
              <button type="button" onClick={() => { setDraftQ(''); setFilter({ q: '' }) }} className={chipCls(true)}>busca: {filters.q} ✕</button>
            )}
            {filters.author && (
              <button type="button" onClick={() => setFilter({ author: '' })} className={chipCls(true)}>autor: {filters.author} ✕</button>
            )}
            {filters.tags.map((itemTag) => (
              <button key={itemTag} type="button" onClick={() => applyTag(itemTag)} className={chipCls(true)}>{itemTag} ✕</button>
            ))}
            <button type="button" onClick={clearFilters} className="px-2 py-1 text-zinc-400 underline">Limpar filtros</button>
          </div>
        )}
      </form>

      <div className="grid gap-4 lg:grid-cols-[1fr_1.15fr]">
        <section className="min-w-0 rounded-xl border border-zinc-800 bg-zinc-900 p-4">
          <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-zinc-500">
            Publicações{items ? ` · ${shown.length}` : ''}
          </h2>
          {items === null ? (
            <p className="text-sm text-zinc-500">Carregando…</p>
          ) : shown.length === 0 ? (
            <p className="text-sm text-zinc-500">
              {filterCount > 0
                ? 'Nada com esses filtros.'
                : worldsOnly ? 'Nenhum mundo publicado ainda.' : 'Nenhuma publicação encontrada.'}
            </p>
          ) : (
            <ul className="flex flex-col gap-3">
              {shown.map((item) => (
                <li key={item.id}>
                  <CatalogCard
                    item={item}
                    selected={detail?.id === item.id}
                    onOpen={() => selectPublication(item.id)}
                    onTag={applyTag}
                    onAuthor={applyAuthor}
                  />
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="min-w-0 rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="catalog-detail">
          {!detail || !snapshot ? (
            <p className="text-sm text-zinc-500">Escolha uma publicação para ver versões, avaliações, remix e jogar.</p>
          ) : (
            <div className="flex flex-col gap-3">
              <div>
                <h2 className="text-xl font-semibold">{detail.title}</h2>
                <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-zinc-500">
                  <span>{kindLabel(detail.kind)}</span>
                  <Link to={profilePath(detail.owner)} className="text-emerald-400 hover:underline">{detail.owner}</Link>
                  {me?.user && me.user !== detail.owner && (
                    <button
                      type="button"
                      data-testid="catalog-follow"
                      disabled={busy}
                      onClick={() => toggleFollow(detail)}
                      className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50"
                    >
                      {detail.following ? 'Seguindo ✓' : 'Seguir'}
                    </button>
                  )}
                  <span>v{detail.selected_version} de {detail.latest_version}</span>
                  <span>{ratingLabel(detail.content_rating)}</span>
                  {detail.visibility !== 'public' && <span className="text-amber-300">{visibilityLabel(detail.visibility)}</span>}
                  {detail.status === 'unpublished' && <span className="text-amber-300">Despublicado</span>}
                </p>
                <p className="mt-1 text-xs text-zinc-500">
                  <span className={detail.rating_count ? 'text-amber-300' : ''}>{ratingText(detail.rating_avg, detail.rating_count)}</span>
                  {' · '}{detail.play_count} partidas · {detail.remix_count} remixes
                </p>
              </div>

              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  data-testid="catalog-play"
                  disabled={busy}
                  onClick={() => play(detail)}
                  className="rounded-lg bg-emerald-700 px-3 py-1.5 text-sm font-semibold text-white hover:bg-emerald-600 disabled:opacity-50"
                >
                  Jogar v{detail.selected_version}
                </button>
                <button
                  type="button"
                  data-testid="catalog-like"
                  disabled={busy}
                  onClick={() => toggleLike(detail)}
                  className="rounded-lg border border-zinc-700 px-3 py-1.5 text-sm text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                >
                  {detail.liked ? 'Curtido' : 'Curtir'} · {detail.like_count}
                </button>
                <button
                  type="button"
                  data-testid="catalog-bookmark"
                  aria-pressed={detail.bookmarked}
                  disabled={busy}
                  onClick={() => toggleBookmark(detail)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 px-3 py-1.5 text-sm text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                >
                  <Bookmark className={`h-4 w-4 ${detail.bookmarked ? 'fill-current text-emerald-400' : ''}`} aria-hidden="true" />
                  {detail.bookmarked ? 'Salvo' : 'Salvar'}
                </button>
                {(detail.remixable || canEdit) && (
                  <button
                    type="button"
                    data-testid="catalog-remix"
                    disabled={busy}
                    onClick={() => remix(detail)}
                    className="rounded-lg border border-zinc-700 px-3 py-1.5 text-sm text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                  >
                    Remix v{detail.selected_version}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => copyLink(detail)}
                  className="rounded-lg border border-zinc-700 px-3 py-1.5 text-sm text-zinc-200 hover:bg-zinc-800"
                >
                  Copiar link
                </button>
                {canDelete && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setRemoving(true)}
                    className="rounded-lg border border-red-900 px-3 py-1.5 text-sm text-red-300 hover:bg-red-950 disabled:opacity-50"
                  >
                    Apagar
                  </button>
                )}
              </div>
              {!detail.remixable && !canEdit && (
                <p className="text-xs text-zinc-500">O autor não liberou remix desta publicação.</p>
              )}
              {removing && (
                <div className="rounded-lg border border-red-900 bg-red-950/40 p-3">
                  <p className="text-sm text-red-100">Apagar «{detail.title}»? As versões saem do catálogo.</p>
                  <div className="mt-2 flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setRemoving(false)}
                      className="rounded-lg border border-zinc-700 px-3 py-1.5 text-sm"
                    >
                      Cancelar
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => remove(detail)}
                      className="rounded-lg bg-red-700 px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50"
                    >
                      Apagar publicação
                    </button>
                  </div>
                </div>
              )}

              <div role="tablist" aria-label="Seções da publicação" className="flex gap-1 border-b border-zinc-800">
                {TABS.filter((row) => !row.authorOnly || canEdit).map((row) => (
                  <button
                    key={row.id}
                    type="button"
                    role="tab"
                    aria-selected={tab === row.id}
                    data-testid={`catalog-tab-${row.id}`}
                    onClick={() => setTab(row.id)}
                    className={`min-h-10 border-b-2 px-3 text-sm ${tab === row.id ? 'border-emerald-500 text-emerald-300' : 'border-transparent text-zinc-400 hover:text-zinc-200'}`}
                  >
                    {row.label}
                  </button>
                ))}
              </div>

              {tab === 'avaliacoes' && <PublicationFeedback key={detail.id} publication={detail} notify={notify} />}
              {tab === 'numeros' && canEdit && <PublicationAnalytics key={detail.id} publication={detail} notify={notify} />}
              {tab === 'sobre' && (
                <>
                  {detail.description && <p className="text-sm text-zinc-300">{detail.description}</p>}
                  {detail.long_description && (
                    <p className="whitespace-pre-wrap text-sm text-zinc-300" data-testid="catalog-long-description">{detail.long_description}</p>
                  )}
                  <WorldSummary summary={snapshot.world_summary} />
                  {snapshot.opening_text ? (
                    <p className="line-clamp-6 whitespace-pre-wrap text-sm text-zinc-400">{snapshot.opening_text}</p>
                  ) : null}
                  <div className="flex flex-wrap gap-1">
                    {(detail.tags || []).map((itemTag) => (
                      <button key={itemTag} type="button" onClick={() => applyTag(itemTag)} className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-300 hover:border-emerald-700">
                        {itemTag}
                      </button>
                    ))}
                  </div>
                  <p className="text-xs text-zinc-500">
                    {(snapshot.links || []).length} links
                    {activeHooks.length ? ` · scripts: ${activeHooks.map(([hook]) => hook).join(', ')}` : ''}
                    {' · '}
                    <span className="font-mono">{(detail.content_hash || '').slice(0, 12)}</span>
                  </p>
                  <div className="flex flex-wrap gap-1">
                    {(detail.versions || []).map((version) => (
                      <button
                        key={version.version}
                        type="button"
                        onClick={() => openPublication(detail.id, version.version)}
                        className={`rounded-full border px-2 py-0.5 text-xs ${
                          version.version === detail.selected_version
                            ? 'border-emerald-600 text-emerald-300'
                            : 'border-zinc-700 text-zinc-300'
                        }`}
                      >
                        v{version.version}
                      </button>
                    ))}
                  </div>
                  {remixNote && remixNote.publicationId === detail.id && (
                    <p className="text-sm text-zinc-400">
                      Scenario {remixNote.scenarioId} · publicação {remixNote.publicationId} v{remixNote.version}
                    </p>
                  )}
                  {canEdit && controls && (
                    <div className="flex flex-col gap-3 rounded-lg border border-zinc-800 p-3" data-testid="catalog-controls">
                      <h3 className="text-sm font-semibold text-zinc-200">Controles do autor</h3>
                      <PublicationControls value={controls} onChange={setControls} showPinned idPrefix="catalog" />
                      <button
                        type="button"
                        data-testid="catalog-save-controls"
                        disabled={busy || !dirty}
                        onClick={saveControls}
                        className="self-end rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-600 disabled:opacity-50"
                      >
                        Salvar controles
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </section>
      </div>

      <form onSubmit={publish} className="rounded-xl border border-zinc-800 bg-zinc-900 p-4">
        <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-zinc-500">Publicar</h2>
        <div className="grid gap-2 sm:grid-cols-[9rem_1fr_1fr_auto]">
          <select
            value={publishForm.kind}
            onChange={(event) => setPublishForm((form) => ({ ...form, kind: event.target.value }))}
            aria-label="Tipo"
            className={inputCls}
          >
            <option value="scenario">Scenario</option>
            <option value="adventure">Aventura</option>
          </select>
          <input
            value={publishForm.source_id}
            onChange={(event) => setPublishForm((form) => ({ ...form, source_id: event.target.value }))}
            placeholder="Id da origem"
            aria-label="Id da origem"
            className={inputCls}
          />
          <input
            value={publishForm.cover_image}
            onChange={(event) => setPublishForm((form) => ({ ...form, cover_image: event.target.value }))}
            placeholder="URL da capa (opcional)"
            aria-label="Capa"
            className={inputCls}
          />
          <button
            type="submit"
            disabled={busy || !publishForm.source_id.trim()}
            className="rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-600 disabled:opacity-50"
          >
            Publicar
          </button>
        </div>
      </form>
      {playTarget && (
        <PublicationPlayModal publication={playTarget} onClose={() => setPlayTarget(null)} />
      )}
    </div>
  )
}
