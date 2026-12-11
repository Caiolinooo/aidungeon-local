// Ilustração de um lugar do mapa escolhida pelo dono: enviar um arquivo ou
// usar uma imagem da galeria. Fica ao lado de "Gerar imagem" na inspeção.
import { useRef, useState } from 'react'
import { setLocationIllustration } from '../api/media.js'
import ImagePicker from './ImagePicker.jsx'
import { useToast } from './Toast.jsx'
import { artFileProblem } from './worldMapView.js'

const btn = 'rounded-md border border-subtle px-3 py-2 text-xs text-secondary hover:bg-elevated disabled:opacity-40'

export default function LocationArtChoice({ adventureId, location, busy = false, onDone }) {
  const toast = useToast()
  const inputRef = useRef(null)
  const [picking, setPicking] = useState(false)
  const [sending, setSending] = useState(false)

  async function send(payload) {
    if (sending) return
    setSending(true)
    try {
      await setLocationIllustration(adventureId, location.id, payload)
      toast('Ilustração trocada.', 'ok')
      await onDone?.()
    } catch (err) {
      toast(err.message)
    } finally {
      setSending(false)
    }
  }

  const locked = busy || sending
  return (
    <>
      <button type="button" disabled={locked} onClick={() => inputRef.current?.click()} className={btn}>
        {sending ? 'Enviando…' : 'Enviar imagem'}
      </button>
      <button type="button" disabled={locked} onClick={() => setPicking(true)} className={btn}>
        Da galeria
      </button>
      <input
        ref={inputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (!file) return
          const problem = artFileProblem(file)
          if (problem) toast(problem)
          else send({ mode: 'upload', file })
        }}
      />
      {picking && (
        <ImagePicker
          title={`Ilustração de ${location.title || 'lugar'}`}
          onPick={(item) => {
            setPicking(false)
            send({ mode: 'image_id', imageId: item.id })
          }}
          onClose={() => setPicking(false)}
        />
      )}
    </>
  )
}
