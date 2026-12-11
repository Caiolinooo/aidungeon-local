import { useState } from 'react'
import { Link } from 'react-router-dom'

import { patchPublication, publishPublication } from '../api/publications.js'
import CatalogCard from './catalog/CatalogCard.jsx'
import PublicationControls, { controlsFrom } from './catalog/PublicationControls.jsx'
import { controlsPatch, parseTags, previewItem, publicationPath } from './catalog/catalogView.js'
import CoverPickerButton from './CoverPickerButton.jsx'
import Modal from './Modal.jsx'
import { useToast } from './Toast.jsx'

const inputCls = 'w-full rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100'

// Publicar a aventura: vitrine (título, descrição, tags, capa), os controles
// do autor e a prévia do cartão como ele vai aparecer no catálogo.
export default function PublicationModal({ adventure, onClose }) {
  const toast = useToast()
  const [form, setForm] = useState({
    title: adventure.title || '', description: adventure.description || '',
    tags: (adventure.tags || []).join(', '), cover_image: '',
  })
  const [controls, setControls] = useState(() => controlsFrom())
  const [busy, setBusy] = useState(false)
  const [published, setPublished] = useState(null)

  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    try {
      const { pinned, ...first } = controls
      const result = await publishPublication({
        kind: 'adventure', source_id: adventure.id,
        title: form.title, description: form.description, cover_image: form.cover_image,
        tags: parseTags(form.tags), ...first,
      })
      const patch = controlsPatch(result, { pinned })
      const final = Object.keys(patch).length ? await patchPublication(result.id, patch) : result
      setPublished({ ...final, created: result.created, selected_version: result.selected_version })
      setControls(controlsFrom(final))
      toast(result.created ? 'Nova versão publicada.' : 'Conteúdo igual ao da última versão: só os controles foram atualizados.')
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }

  const preview = previewItem({ ...form, ...controls }, {
    ...(published || {}), kind: 'adventure', owner: adventure.owner || published?.owner || '',
  })
  return (
    <Modal title="Publicar aventura" onClose={onClose} wide minimizable={false}>
      <form onSubmit={submit} className="flex flex-col gap-3">
        <p className="text-sm text-zinc-400">Publica um snapshot sem ações, memórias, jogadores ou retratos. Cada versão é imutável; os controles você muda quando quiser.</p>
        <input aria-label="Título da publicação" required value={form.title} className={inputCls}
          onChange={(event) => setForm({ ...form, title: event.target.value })} />
        <textarea aria-label="Descrição da publicação" value={form.description} rows={3} className={inputCls}
          onChange={(event) => setForm({ ...form, description: event.target.value })} />
        <input aria-label="Tags da publicação" value={form.tags} placeholder="fantasia, mistério" className={inputCls}
          onChange={(event) => setForm({ ...form, tags: event.target.value })} />
        <input aria-label="URL da capa" value={form.cover_image} placeholder="URL da capa (opcional)" className={inputCls}
          onChange={(event) => setForm({ ...form, cover_image: event.target.value })} />
        <CoverPickerButton onChange={(cover_image) => setForm((current) => ({ ...current, cover_image }))} />
        <PublicationControls value={controls} onChange={setControls} showPinned idPrefix="publish" />
        <div data-testid="publication-preview">
          <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-zinc-500">Como aparece no catálogo</div>
          <CatalogCard item={preview} preview />
        </div>
        {published && (
          <p className="text-sm text-emerald-400">
            Versão {published.selected_version} publicada.{' '}
            <Link className="underline" to={publicationPath(published.id)}>Abrir no catálogo</Link>
          </p>
        )}
        <button disabled={busy || !form.title.trim()} className="self-end rounded-lg bg-emerald-700 px-5 py-2 text-sm font-semibold disabled:opacity-50">
          {busy ? 'Publicando…' : published ? 'Publicar de novo' : 'Publicar versão'}
        </button>
      </form>
    </Modal>
  )
}
