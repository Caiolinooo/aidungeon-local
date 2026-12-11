// Miniatura autenticada que só busca o arquivo quando entra na tela.
import { useEffect, useRef, useState } from 'react'
import { fetchImageFile } from '../api/media.js'

export default function GalleryThumb({ imageId, alt = '', className = '', fetcher = fetchImageFile }) {
  const holder = useRef(null)
  const [url, setUrl] = useState('')
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    setUrl('')
    setFailed(false)
    if (!imageId) return undefined
    let dead = false
    let made = ''
    const load = () => {
      fetcher(imageId).then((blob) => {
        if (dead) return
        made = URL.createObjectURL(blob)
        setUrl(made)
      }).catch(() => {
        if (!dead) setFailed(true)
      })
    }
    const node = holder.current
    let observer = null
    if (node && typeof IntersectionObserver === 'function') {
      observer = new IntersectionObserver((entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          observer.disconnect()
          load()
        }
      }, { rootMargin: '300px' })
      observer.observe(node)
    } else {
      load()
    }
    return () => {
      dead = true
      observer?.disconnect()
      if (made) URL.revokeObjectURL(made)
    }
  }, [imageId, fetcher])

  return (
    <span ref={holder} className={`flex items-center justify-center overflow-hidden bg-black ${className}`}>
      {url
        ? <img src={url} alt={alt} className="h-full w-full object-cover" />
        : <span className="text-[10px] text-muted">{failed ? 'sem arquivo' : '…'}</span>}
    </span>
  )
}
