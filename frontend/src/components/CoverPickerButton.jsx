// "Escolher da galeria" para um campo de capa. A imagem escolhida é copiada
// para uma capa do servidor e `onChange` recebe a URL pronta para o campo.
import { useState } from 'react'
import { createCover } from '../api/media.js'
import ImagePicker from './ImagePicker.jsx'
import { useToast } from './Toast.jsx'

export default function CoverPickerButton({ onChange, className = '' }) {
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const pick = async (item) => {
    setOpen(false)
    setBusy(true)
    try {
      const cover = await createCover(item.id)
      onChange?.(cover.cover_image)
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button
        type="button"
        disabled={busy}
        onClick={() => setOpen(true)}
        className={className || 'self-start rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50'}
      >
        {busy ? 'Preparando a capa…' : 'Escolher capa da galeria'}
      </button>
      {open && <ImagePicker title="Escolher capa" onPick={pick} onClose={() => setOpen(false)} />}
    </>
  )
}
