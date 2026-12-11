import { useCallback, useEffect, useRef, useState } from 'react'
import { ImageUp, Undo2 } from 'lucide-react'

import { api } from '../api.js'
import { portraitHistory, revertPortrait, uploadPortrait } from '../api/portraits.js'
import { PORTRAIT_TYPES, portraitFileError, portraitOrigin, previousPortraits } from './portraitView.js'
import { useToast } from './Toast.jsx'

const focusRing =
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-500'

// Imagem do jogo por fetch autenticado (o <img> não manda o Bearer).
function PortraitImage({ imageId, alt, className = '' }) {
  const [src, setSrc] = useState('')
  useEffect(() => {
    if (!imageId) return undefined
    let url = ''
    let alive = true
    api.fetchImageBlob(imageId)
      .then((blob) => {
        if (!alive) return
        url = URL.createObjectURL(blob)
        setSrc(url)
      })
      .catch(() => {})
    return () => {
      alive = false
      if (url) URL.revokeObjectURL(url)
      setSrc('')
    }
  }, [imageId])
  return (
    <div className={`overflow-hidden rounded-lg border border-zinc-700 bg-zinc-900 ${className}`}>
      {src ? <img src={src} alt={alt} className="h-full w-full object-cover" /> : <div className="h-full w-full animate-pulse bg-zinc-800" aria-hidden="true" />}
    </div>
  )
}

// Retrato do personagem na ficha: enviar a própria imagem (usada como está),
// ver os retratos anteriores lado a lado com o atual e voltar a um deles.
export default function CharacterPortraitPanel({ adventureId, cardId, disabled = false }) {
  const toast = useToast()
  const fileRef = useRef(null)
  const [view, setView] = useState(null)
  const [busy, setBusy] = useState('')
  const [compare, setCompare] = useState('')

  const load = useCallback(async () => {
    try {
      setView(await portraitHistory(adventureId, cardId))
    } catch {
      setView({ current: null, history: [] })
    }
  }, [adventureId, cardId])

  useEffect(() => { load() }, [load])

  const previous = previousPortraits(view)
  const compared = previous.find((item) => item.id === compare) || null

  const upload = async (event) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    const problem = portraitFileError(file)
    if (problem) {
      toast(problem)
      return
    }
    setBusy('upload')
    try {
      setView(await uploadPortrait(adventureId, cardId, file))
      setCompare('')
      toast('Retrato enviado. Ele vale como está.', 'success')
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy('')
    }
  }

  const revert = async (imageId) => {
    setBusy('revert')
    try {
      setView(await revertPortrait(adventureId, cardId, imageId))
      setCompare('')
      toast('Retrato anterior de volta.', 'success')
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy('')
    }
  }

  const locked = disabled || Boolean(busy)
  return (
    <section aria-label="Retrato" className="rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
      <div className="flex flex-wrap items-start gap-3">
        {view?.current ? (
          <PortraitImage imageId={view.current.id} alt="Retrato atual" className="h-24 w-24 shrink-0" />
        ) : (
          <div className="flex h-24 w-24 shrink-0 items-center justify-center rounded-lg border border-dashed border-zinc-700 text-center text-[11px] text-zinc-500">
            {view ? 'Sem retrato' : 'Carregando…'}
          </div>
        )}
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">Retrato</p>
            <p className="text-xs text-zinc-400">
              {view?.current ? portraitOrigin(view.current) : 'O jogo gera um a partir da aparência, ou você envia o seu.'}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <input ref={fileRef} type="file" accept={PORTRAIT_TYPES.join(',')} className="hidden" onChange={upload} />
            <button
              type="button"
              onClick={() => fileRef.current?.click()}
              disabled={locked}
              className={`inline-flex min-h-11 items-center gap-2 rounded-lg border border-zinc-700 px-3 text-sm text-zinc-200 hover:bg-zinc-800 disabled:opacity-40 ${focusRing}`}
            >
              <ImageUp className="h-4 w-4" aria-hidden="true" />
              {busy === 'upload' ? 'Enviando…' : 'Enviar meu retrato'}
            </button>
            {previous.length > 0 && (
              <button
                type="button"
                onClick={() => revert()}
                disabled={locked}
                className={`inline-flex min-h-11 items-center gap-2 rounded-lg border border-zinc-700 px-3 text-sm text-zinc-200 hover:bg-zinc-800 disabled:opacity-40 ${focusRing}`}
              >
                <Undo2 className="h-4 w-4" aria-hidden="true" />
                {busy === 'revert' ? 'Voltando…' : 'Voltar ao anterior'}
              </button>
            )}
          </div>
          <p className="text-[11px] text-zinc-500">JPEG, PNG ou WebP, até 8 MB. A imagem enviada é usada como está.</p>
        </div>
      </div>

      {previous.length > 0 && (
        <div className="mt-3 border-t border-zinc-800 pt-3">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-500">
            Retratos anteriores · toque para comparar
          </p>
          <ul className="flex gap-2 overflow-x-auto pb-1">
            {previous.map((item, index) => (
              <li key={item.id} className="shrink-0">
                <button
                  type="button"
                  onClick={() => setCompare(compare === item.id ? '' : item.id)}
                  aria-pressed={compare === item.id}
                  aria-label={`Comparar com o retrato anterior ${index + 1} (${portraitOrigin(item).toLowerCase()})`}
                  className={`block rounded-lg border-2 ${compare === item.id ? 'border-emerald-500' : 'border-transparent'} ${focusRing}`}
                >
                  <PortraitImage imageId={item.id} alt="" className="h-16 w-16" />
                </button>
              </li>
            ))}
          </ul>
          {compared && (
            <div className="mt-3 flex flex-col gap-2">
              <div className="grid w-full grid-cols-2 gap-3 sm:max-w-md">
                <figure className="flex min-w-0 flex-col gap-1">
                  <PortraitImage imageId={view.current?.id} alt="Retrato atual" className="aspect-square w-full" />
                  <figcaption className="text-center text-xs text-zinc-400">Atual · {portraitOrigin(view.current).toLowerCase()}</figcaption>
                </figure>
                <figure className="flex min-w-0 flex-col gap-1">
                  <PortraitImage imageId={compared.id} alt="Retrato anterior" className="aspect-square w-full" />
                  <figcaption className="text-center text-xs text-zinc-400">Anterior · {portraitOrigin(compared).toLowerCase()}</figcaption>
                </figure>
              </div>
              <button
                type="button"
                onClick={() => revert(compared.id)}
                disabled={locked}
                className={`min-h-11 self-end rounded-lg bg-emerald-700 px-4 text-sm font-semibold text-white hover:bg-emerald-600 disabled:opacity-50 ${focusRing}`}
              >
                {busy === 'revert' ? 'Voltando…' : 'Usar o anterior'}
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
