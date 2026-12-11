// URLs de blob para imagens autenticadas (<img> não manda o Bearer).
// Cada id é buscado uma vez; tudo é revogado quando o componente sai.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

export function useImageUrls(ids, fetcher = api.fetchImageBlob) {
  const [urls, setUrls] = useState({})
  const made = useRef(new Map())
  const key = (ids || []).filter(Boolean).join(',')

  useEffect(() => {
    let dead = false
    for (const id of key ? key.split(',') : []) {
      if (made.current.has(id)) continue
      made.current.set(id, '')
      fetcher(id).then((blob) => {
        const url = URL.createObjectURL(blob)
        if (dead && !made.current.has(id)) {
          URL.revokeObjectURL(url)
          return
        }
        made.current.set(id, url)
        setUrls((prev) => ({ ...prev, [id]: url }))
      }).catch(() => {
        made.current.delete(id)
      })
    }
    return () => {
      dead = true
    }
  }, [key, fetcher])

  useEffect(() => () => {
    for (const url of made.current.values()) if (url) URL.revokeObjectURL(url)
    made.current = new Map()
  }, [])

  return urls
}
