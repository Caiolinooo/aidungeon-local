import { useId, useState } from 'react'
import { Link } from 'react-router-dom'
import { Send } from 'lucide-react'

import { patchPublication, publishPublication } from '../api/publications.js'
import CatalogCard from './catalog/CatalogCard.jsx'
import PublicationControls, { controlsFrom } from './catalog/PublicationControls.jsx'
import { controlsPatch, parseTags, previewItem, publicationPath } from './catalog/catalogView.js'
import CoverPickerButton from './CoverPickerButton.jsx'
import Modal from './Modal.jsx'
import { Field, btnPrimary, btnSecondary, inputCls, labelCls } from './modalUi.jsx'
import { useToast } from './Toast.jsx'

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
  const formId = useId()
  return (
    <Modal
      title="Publicar aventura"
      icon={Send}
      onClose={onClose}
      wide
      minimizable={false}
      footer={(
        <>
          {published && (
            <p className="mr-auto min-w-0 text-sm text-emerald-400" role="status">
              Versão {published.selected_version} publicada.{' '}
              <Link className="underline" to={publicationPath(published.id)}>Abrir no catálogo</Link>
            </p>
          )}
          <button type="button" onClick={onClose} className={btnSecondary}>{published ? 'Fechar' : 'Cancelar'}</button>
          <button type="submit" form={formId} disabled={busy || !form.title.trim()} className={btnPrimary}>
            {busy ? 'Publicando…' : published ? 'Publicar de novo' : 'Publicar versão'}
          </button>
        </>
      )}
    >
      <form id={formId} onSubmit={submit} className="flex flex-col gap-4">
        <p className="text-sm text-secondary">Publica uma cópia sem ações, memórias, jogadores ou retratos. Cada versão é imutável; os controles você muda quando quiser.</p>
        <Field label="Título">
          <input aria-label="Título da publicação" required value={form.title} className={inputCls}
            onChange={(event) => setForm({ ...form, title: event.target.value })} />
        </Field>
        <Field label="Descrição" hint="Uma ou duas frases para o cartão do catálogo.">
          <textarea aria-label="Descrição da publicação" value={form.description} rows={3} className={`${inputCls} resize-y`}
            onChange={(event) => setForm({ ...form, description: event.target.value })} />
        </Field>
        <Field label="Tags" hint="Separe com vírgulas.">
          <input aria-label="Tags da publicação" value={form.tags} placeholder="fantasia, mistério" className={inputCls}
            onChange={(event) => setForm({ ...form, tags: event.target.value })} />
        </Field>
        <Field label="Capa (opcional)" as="div" hint="Cole o endereço de uma imagem ou escolha uma da sua galeria.">
          <div className="flex flex-col gap-2 sm:flex-row">
            <input aria-label="URL da capa" value={form.cover_image} placeholder="https://…" className={`${inputCls} min-w-0 sm:flex-1`}
              onChange={(event) => setForm({ ...form, cover_image: event.target.value })} />
            <CoverPickerButton
              className={`${btnSecondary} whitespace-nowrap`}
              onChange={(cover_image) => setForm((current) => ({ ...current, cover_image }))}
            />
          </div>
        </Field>
        <PublicationControls value={controls} onChange={setControls} showPinned idPrefix="publish" />
        <div data-testid="publication-preview">
          <div className={`${labelCls} mb-1.5`}>Como aparece no catálogo</div>
          <CatalogCard item={preview} preview />
        </div>
      </form>
    </Modal>
  )
}
