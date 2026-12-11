// Arte de um item do inventário: gerar, enviar um arquivo ou usar uma imagem
// da galeria. Montado na linha do item (drawer/SimTab.jsx).
import { useEffect, useRef, useState } from 'react'
import { ImagePlus } from 'lucide-react'
import { setItemImage } from '../api/media.js'
import ImagePicker from './ImagePicker.jsx'
import { itemImageMessage, shouldPoll } from './itemImageView.js'
import { useToast } from './Toast.jsx'

export default function ItemImageButton({ adventureId, name, imageId = '', disabled = false, onChanged }) {
  const hasImage = Boolean(imageId)
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const rootRef = useRef(null)
  const inputRef = useRef(null)
  // Arte pedida ao pintor: id que estava na linha quando o pedido saiu.
  const [waitingFrom, setWaitingFrom] = useState(null)

  // A arte gerada chega depois: pergunta de novo até o id da linha mudar.
  useEffect(() => {
    if (waitingFrom === null) return undefined
    if (imageId !== waitingFrom) {
      setWaitingFrom(null)
      return undefined
    }
    let left = 24
    const timer = setInterval(() => {
      left -= 1
      onChanged?.()
      if (left <= 0) setWaitingFrom(null)
    }, 5000)
    return () => clearInterval(timer)
  }, [waitingFrom, imageId, onChanged])

  useEffect(() => {
    if (!open) return undefined
    const onPointer = (event) => {
      if (!rootRef.current?.contains(event.target)) setOpen(false)
    }
    const onKey = (event) => {
      if (event.key === 'Escape') setOpen(false)
    }
    window.addEventListener('pointerdown', onPointer, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('pointerdown', onPointer, true)
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  const send = async (payload) => {
    setOpen(false)
    setBusy(true)
    try {
      const result = await setItemImage(adventureId, name, payload)
      toast(itemImageMessage(result, name))
      if (shouldPoll(result)) setWaitingFrom(imageId)
      onChanged?.(result)
    } catch (error) {
      toast(itemImageMessage({ error }, name))
    } finally {
      setBusy(false)
    }
  }

  const option = 'block w-full px-3 py-2 text-left text-xs text-primary hover:bg-surface'
  return (
    <span ref={rootRef} className="relative inline-flex">
      <button
        type="button"
        disabled={disabled || busy || waitingFrom !== null}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`${hasImage ? 'Trocar' : 'Escolher'} a arte de ${name}`}
        title={hasImage ? 'Trocar a arte do item' : 'Dar uma arte ao item'}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex h-7 w-7 items-center justify-center rounded-md text-accent-pri hover:bg-elevated disabled:opacity-40"
      >
        <ImagePlus size={14} aria-hidden="true" />
      </button>
      {open && (
        <span role="menu" className="absolute right-0 top-full z-20 mt-1 w-44 overflow-hidden rounded-lg border border-subtle bg-elevated shadow-xl">
          <button type="button" role="menuitem" className={option} onClick={() => send({ mode: 'generate' })}>
            {hasImage ? 'Gerar outra arte' : 'Gerar arte'}
          </button>
          <button type="button" role="menuitem" className={option} onClick={() => inputRef.current?.click()}>
            Enviar imagem
          </button>
          <button type="button" role="menuitem" className={option} onClick={() => { setOpen(false); setPicking(true) }}>
            Escolher da galeria
          </button>
        </span>
      )}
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
          if (file) send({ mode: 'upload', file })
        }}
      />
      {picking && (
        <ImagePicker
          title={`Arte de ${name}`}
          kind="item"
          onClose={() => setPicking(false)}
          onPick={(item) => {
            setPicking(false)
            send({ mode: 'image_id', imageId: item.id })
          }}
        />
      )}
    </span>
  )
}
