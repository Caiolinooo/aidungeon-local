// Galeria pessoal (/galeria): todas as imagens das minhas aventuras, por
// aventura, com favoritas, coleções, busca, baixar e apagar.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Download, Image as ImageIcon, Star, Trash2, X } from 'lucide-react'

import {
  deleteCollection, deleteImage, fetchImageFile, getPortraitProgress, listMyImages, markImage,
  queueMissingPortraits, renameCollection,
} from '../api/media.js'
import GalleryThumb from '../components/GalleryThumb.jsx'
import { promptDialog } from '../components/askDialog.js'
import Modal from '../components/Modal.jsx'
import { Field, btnRowDanger, btnSecondary } from '../components/modalUi.jsx'
import { useToast } from '../components/Toast.jsx'
import { useConfirm } from '../confirm.jsx'
import {
  KIND_FILTERS, applyMark, cleanCollection, countText, downloadName, emptyText, groupByAdventure,
  kindLabel, playLink, portraitProgressView, searchParams,
} from './galleryView.js'

const PAGE = 120
const inputCls =
  'rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-600'
const chipCls = (on) => `rounded-full border px-3 py-1 text-xs transition ${
  on ? 'border-emerald-600 bg-emerald-900/40 text-emerald-200' : 'border-zinc-700 text-zinc-300 hover:bg-zinc-800'
}`
const btnCls =
  'inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-40'

async function saveToDisk(item) {
  const blob = await fetchImageFile(item.id)
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = downloadName(item, blob.type || 'image/png')
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}

// "Gerar retratos que faltam": o job já existe; aqui ele ganha botão e barra.
function PortraitBatch({ adventureId }) {
  const toast = useToast()
  const [progress, setProgress] = useState(null)
  const view = portraitProgressView(progress)

  useEffect(() => {
    let dead = false
    getPortraitProgress(adventureId).then((next) => !dead && setProgress(next)).catch(() => {})
    return () => {
      dead = true
    }
  }, [adventureId])

  useEffect(() => {
    if (!view.busy) return undefined
    const timer = setInterval(() => {
      getPortraitProgress(adventureId).then(setProgress).catch(() => {})
    }, 3000)
    return () => clearInterval(timer)
  }, [adventureId, view.busy])

  if (!progress || !progress.characters) return null
  const start = async () => {
    try {
      setProgress(await queueMissingPortraits(adventureId))
    } catch (error) {
      toast(error.code === 'image_disabled' ? 'A geração de imagens está desligada nas Configurações.' : error.message)
    }
  }
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs text-zinc-400">
      <span role="status">{view.text}</span>
      {(view.busy || view.canQueue) && (
        <span
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={progress.characters}
          aria-valuenow={progress.with_portrait}
          aria-label="Retratos prontos"
          className="h-1.5 w-24 overflow-hidden rounded-full bg-zinc-800"
        >
          <span className="block h-full bg-emerald-600 transition-all" style={{ width: `${Math.round(view.fraction * 100)}%` }} />
        </span>
      )}
      {view.canQueue && (
        <button type="button" onClick={start} className={btnCls}>Gerar retratos que faltam</button>
      )}
    </div>
  )
}

function Detail({ item, collections, onClose, onMarked, onDeleted }) {
  const toast = useToast()
  const confirm = useConfirm()
  const [url, setUrl] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let dead = false
    let made = ''
    fetchImageFile(item.id).then((blob) => {
      if (dead) return
      made = URL.createObjectURL(blob)
      setUrl(made)
    }).catch(() => {})
    return () => {
      dead = true
      if (made) URL.revokeObjectURL(made)
    }
  }, [item.id])

  const mark = async (collection, on) => {
    setBusy(true)
    try {
      onMarked(await markImage(item.id, { collection, on }))
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }
  const addToCollection = (event) => {
    event.preventDefault()
    const clean = cleanCollection(name)
    if (!clean) return
    setName('')
    mark(clean, true)
  }
  const remove = async () => {
    if (!confirm.ask(`del-${item.id}`, 'Apagar esta imagem de vez? Ela some da aventura também.')) return
    setBusy(true)
    try {
      await deleteImage(item.id)
      onDeleted(item.id)
    } catch (error) {
      toast(error.message)
      setBusy(false)
    }
  }
  const download = () => saveToDisk(item).catch((error) => toast(error.message))

  return (
    <Modal
      title={item.label}
      icon={ImageIcon}
      onClose={onClose}
      wide
      minimizable={false}
      footer={<button type="button" onClick={onClose} className={btnSecondary}>Fechar</button>}
    >
      <div className="flex flex-col gap-4">
        <div className="flex max-h-[50dvh] min-h-32 items-center justify-center overflow-hidden rounded-lg bg-black">
          {url
            ? <img src={url} alt={item.label} className="max-h-[50dvh] w-auto max-w-full object-contain" />
            : <span className="text-xs text-muted">Carregando…</span>}
        </div>
        <p className="text-xs text-muted">
          {kindLabel(item.kind)} · {item.adventure_title || 'Aventura sem título'}
          {item.created_at ? ` · ${new Date(item.created_at).toLocaleDateString('pt-BR')}` : ''}
          {item.uploaded ? ' · enviada por você' : ''}
        </p>
        {item.prompt && (
          <details className="text-xs text-secondary">
            <summary className="flex min-h-9 cursor-pointer items-center text-primary">Descrição usada na geração</summary>
            <p className="mt-1 whitespace-pre-wrap break-words">{item.prompt}</p>
          </details>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy}
            aria-pressed={item.favorite}
            onClick={() => mark('', !item.favorite)}
            className={btnCls}
          >
            <Star size={14} aria-hidden="true" className={item.favorite ? 'fill-current text-emerald-400' : ''} />
            {item.favorite ? 'Favorita' : 'Favoritar'}
          </button>
          <Link to={playLink(item)} className={btnCls}>Abrir na aventura</Link>
          <button type="button" onClick={download} className={btnCls}>
            <Download size={14} aria-hidden="true" /> Baixar
          </button>
          {item.can_delete && (
            <button type="button" disabled={busy} onClick={remove} className={btnRowDanger}>
              <Trash2 size={14} aria-hidden="true" /> Apagar
            </button>
          )}
        </div>
        {confirm.bar}
        <Field label="Coleções" as="div" className="border-t border-subtle pt-4" hint={item.collections.length ? 'Toque numa coleção para tirar a imagem dela.' : 'Esta imagem ainda não está em nenhuma coleção.'}>
          {item.collections.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-1.5">
              {item.collections.map((collection) => (
                <button
                  key={collection}
                  type="button"
                  disabled={busy}
                  onClick={() => mark(collection, false)}
                  title={`Tirar de ${collection}`}
                  aria-label={`Tirar de ${collection}`}
                  className="inline-flex min-h-9 items-center gap-1 rounded-full border border-emerald-700 bg-emerald-900/30 px-3 text-xs text-emerald-200 hover:bg-emerald-900/60 disabled:opacity-50"
                >
                  {collection}
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              ))}
            </div>
          )}
          <form onSubmit={addToCollection} className="flex gap-2">
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              list="galeria-colecoes"
              maxLength={60}
              placeholder="Nome da coleção"
              aria-label="Adicionar a uma coleção"
              className={`${inputCls} min-w-0 flex-1`}
            />
            <datalist id="galeria-colecoes">
              {collections.map((collection) => <option key={collection.name} value={collection.name} />)}
            </datalist>
            <button type="submit" disabled={busy || !cleanCollection(name)} className={btnCls}>Adicionar</button>
          </form>
        </Field>
      </div>
    </Modal>
  )
}

export default function Gallery() {
  const toast = useToast()
  const confirm = useConfirm()
  const [filters, setFilters] = useState({ q: '', kind: '', scope: 'all', collection: '' })
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [openId, setOpenId] = useState(null)
  const request = useRef(0)

  const load = useCallback(async (current, offset = 0) => {
    const id = ++request.current
    setLoading(true)
    try {
      const next = await listMyImages({ ...searchParams(current), limit: PAGE, offset })
      if (id !== request.current) return
      setData((prev) => (offset > 0 && prev ? { ...next, items: [...prev.items, ...next.items] } : next))
    } catch (error) {
      if (id === request.current) toast(error.message)
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [toast])

  // A busca espera a pessoa parar de digitar.
  useEffect(() => {
    const timer = setTimeout(() => load(filters), filters.q ? 300 : 0)
    return () => clearTimeout(timer)
  }, [filters, load])

  const items = data?.items || []
  const collections = data?.collections || []
  const groups = groupByAdventure(items)
  const open = items.find((item) => item.id === openId) || null
  const scopeValue = filters.scope === 'collection' ? `c:${filters.collection}` : filters.scope

  const onScope = (value) => {
    if (value.startsWith('c:')) setFilters((f) => ({ ...f, scope: 'collection', collection: value.slice(2) }))
    else setFilters((f) => ({ ...f, scope: value, collection: '' }))
  }
  const onMarked = (marked) => {
    setData((prev) => (prev ? {
      ...prev, items: applyMark(prev.items, marked), collections: marked.all_collections || prev.collections,
    } : prev))
  }
  const onDeleted = (imageId) => {
    setOpenId(null)
    setData((prev) => (prev ? {
      ...prev, items: prev.items.filter((item) => item.id !== imageId), total: Math.max(0, prev.total - 1),
    } : prev))
    toast('Imagem apagada.')
  }
  const rename = async () => {
    const answer = await promptDialog('Novo nome da coleção', filters.collection, { title: 'Renomear coleção', confirmLabel: 'Renomear', maxLength: 60 })
    const next = cleanCollection(answer || '')
    if (!next || next === filters.collection) return
    try {
      await renameCollection(filters.collection, next)
      setFilters((f) => ({ ...f, collection: next }))
    } catch (error) {
      toast(error.message)
    }
  }
  const dropCollection = async () => {
    if (!confirm.ask(`col-${filters.collection}`, `Desfazer a coleção “${filters.collection}”? As imagens continuam na galeria.`)) return
    try {
      await deleteCollection(filters.collection)
      setFilters((f) => ({ ...f, scope: 'all', collection: '' }))
    } catch (error) {
      toast(error.message)
    }
  }

  return (
    <div className="mx-auto flex h-full max-w-7xl flex-col gap-4 overflow-y-auto px-4 py-8 text-zinc-100">
      <div>
        <Link to="/" className="text-sm text-emerald-400 hover:underline">← Início</Link>
        <h1 className="mt-2 text-2xl font-bold">Galeria</h1>
        <p className="text-sm text-zinc-500">
          Cenas, retratos, locais e itens das aventuras que você criou ou das quais participa.
        </p>
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex flex-col gap-2 sm:flex-row">
          <input
            type="search"
            value={filters.q}
            onChange={(event) => setFilters((f) => ({ ...f, q: event.target.value }))}
            placeholder="Buscar por personagem, lugar ou descrição"
            aria-label="Buscar na galeria"
            className={`${inputCls} min-w-0 flex-1`}
          />
          <select
            value={scopeValue}
            onChange={(event) => onScope(event.target.value)}
            aria-label="Mostrar"
            className={`${inputCls} sm:w-56`}
          >
            <option value="all">Todas as imagens</option>
            <option value="favorites">Favoritas</option>
            {collections.map((collection) => (
              <option key={collection.name} value={`c:${collection.name}`}>
                Coleção: {collection.name} ({collection.count})
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Tipo de imagem">
          {KIND_FILTERS.map((kind) => (
            <button
              key={kind.id || 'all'}
              type="button"
              aria-pressed={filters.kind === kind.id}
              onClick={() => setFilters((f) => ({ ...f, kind: kind.id }))}
              className={chipCls(filters.kind === kind.id)}
            >
              {kind.label}
            </button>
          ))}
          <span className="ml-auto text-xs text-zinc-500" role="status">
            {loading ? 'Carregando…' : countText(items.length, data?.total || 0)}
          </span>
        </div>
        {filters.scope === 'collection' && (
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={rename} className={btnCls}>Renomear coleção</button>
            <button type="button" onClick={dropCollection} className={btnCls}>Desfazer coleção</button>
          </div>
        )}
        {confirm.bar}
      </div>

      {!loading && items.length === 0 && (
        <p className="rounded-lg border border-dashed border-zinc-700 p-6 text-center text-sm text-zinc-400">
          {emptyText(filters)}
        </p>
      )}

      {groups.map((group) => (
        <section key={group.id} aria-label={group.title} className="flex flex-col gap-2">
          <div className="flex flex-col gap-1 border-b border-zinc-800 pb-2 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 items-baseline gap-2">
              <h2 className="truncate text-base font-semibold">{group.title}</h2>
              <span className="shrink-0 text-xs text-zinc-500">{countText(group.items.length, group.items.length)}</span>
              <Link to={`/play/${group.id}`} className="shrink-0 text-xs text-emerald-400 hover:underline">Abrir aventura</Link>
            </div>
            <PortraitBatch adventureId={group.id} />
          </div>
          <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">
            {group.items.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => setOpenId(item.id)}
                  className="group relative block w-full overflow-hidden rounded-lg border border-zinc-800 text-left hover:border-emerald-600 focus-visible:border-emerald-500"
                >
                  <GalleryThumb imageId={item.id} alt={item.label} className="aspect-[4/3] w-full" />
                  <span className="absolute inset-x-0 bottom-0 flex items-center gap-1 bg-canvas/85 px-2 py-1 text-[11px]">
                    {item.favorite && <Star size={11} aria-label="Favorita" className="shrink-0 fill-current text-emerald-400" />}
                    <span className="min-w-0 flex-1 truncate text-zinc-200">{item.label}</span>
                    <span className="shrink-0 text-zinc-500">{kindLabel(item.kind)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}

      {data && items.length < data.total && (
        <button type="button" disabled={loading} onClick={() => load(filters, items.length)} className={`${btnCls} self-center`}>
          Carregar mais
        </button>
      )}

      {open && (
        <Detail
          item={open}
          collections={collections}
          onClose={() => setOpenId(null)}
          onMarked={onMarked}
          onDeleted={onDeleted}
        />
      )}
    </div>
  )
}
