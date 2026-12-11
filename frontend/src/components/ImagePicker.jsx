// Escolher uma imagem que já existe na galeria: capa de publicação ou de
// mundo, retrato de card, ilustração de local, arte de item.
//
//   <ImagePicker title="Escolher capa" onPick={(item) => …} onClose={…} />
//
// `onPick` recebe o item da galeria ({ id, label, kind, adventure_title… }).
// O que fazer com ele (copiar para capa, para o card…) é de quem chama.
import { useEffect, useRef, useState } from 'react'
import { listMyImages } from '../api/media.js'
import { KIND_FILTERS, countText, emptyText, kindLabel, searchParams } from '../pages/galleryView.js'
import GalleryThumb from './GalleryThumb.jsx'
import Modal from './Modal.jsx'

const PAGE = 60

export default function ImagePicker({ title = 'Escolher da galeria', kind = '', onPick, onClose }) {
  const [filters, setFilters] = useState({ q: '', kind, scope: 'all', collection: '' })
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const request = useRef(0)

  useEffect(() => {
    const id = ++request.current
    setLoading(true)
    const timer = setTimeout(() => {
      listMyImages({ ...searchParams(filters), limit: PAGE }).then((next) => {
        if (id !== request.current) return
        setData(next)
        setError('')
      }).catch((err) => {
        if (id === request.current) setError(err.message || 'Não foi possível abrir a galeria.')
      }).finally(() => {
        if (id === request.current) setLoading(false)
      })
    }, filters.q ? 300 : 0)
    return () => clearTimeout(timer)
  }, [filters])

  const items = data?.items || []
  return (
    <Modal title={title} onClose={onClose} wide minimizable={false}>
      <div className="flex flex-col gap-2">
        <input
          type="search"
          value={filters.q}
          onChange={(event) => setFilters((f) => ({ ...f, q: event.target.value }))}
          placeholder="Buscar por personagem, lugar ou descrição"
          aria-label="Buscar na galeria"
          className="w-full rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-600"
        />
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Tipo de imagem">
          {KIND_FILTERS.map((option) => (
            <button
              key={option.id || 'all'}
              type="button"
              aria-pressed={filters.kind === option.id}
              onClick={() => setFilters((f) => ({ ...f, kind: option.id }))}
              className={`rounded-full border px-2.5 py-0.5 text-xs ${
                filters.kind === option.id
                  ? 'border-emerald-600 bg-emerald-900/40 text-emerald-200'
                  : 'border-zinc-700 text-zinc-300 hover:bg-zinc-800'
              }`}
            >
              {option.label}
            </button>
          ))}
          <label className="ml-auto flex items-center gap-1 text-xs text-zinc-400">
            <input
              type="checkbox"
              checked={filters.scope === 'favorites'}
              onChange={(event) => setFilters((f) => ({ ...f, scope: event.target.checked ? 'favorites' : 'all' }))}
              className="accent-emerald-600"
            />
            Só favoritas
          </label>
        </div>
        <p className="text-xs text-zinc-500" role="status">
          {error || (loading ? 'Carregando…' : items.length ? countText(items.length, data?.total || 0) : emptyText(filters))}
        </p>
        <ul className="grid max-h-[50dvh] grid-cols-3 gap-2 overflow-y-auto sm:grid-cols-4">
          {items.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                onClick={() => onPick?.(item)}
                title={`${item.label} · ${item.adventure_title || 'Aventura sem título'}`}
                className="relative block w-full overflow-hidden rounded-lg border border-zinc-800 text-left hover:border-emerald-600 focus-visible:border-emerald-500"
              >
                <GalleryThumb imageId={item.id} alt={item.label} className="aspect-[4/3] w-full" />
                <span className="absolute inset-x-0 bottom-0 flex gap-1 bg-canvas/85 px-1.5 py-0.5 text-[10px]">
                  <span className="min-w-0 flex-1 truncate text-zinc-200">{item.label}</span>
                  <span className="shrink-0 text-zinc-500">{kindLabel(item.kind)}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </Modal>
  )
}
