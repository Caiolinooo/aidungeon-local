import { useEffect, useState } from 'react'
import { api } from '../api.js'

const defaultOptions = ['M1', 'M2', 'M3', 'F1', 'F2', 'F3'].map((id) => ({ id, name: id }))

export function useNpcVoices(currentUser) {
  const [voices, setVoices] = useState(null)
  const options = voices && voices.user === currentUser ? voices.options : defaultOptions

  useEffect(() => {
    if (!currentUser) return
    const controller = new AbortController()
    api.voice.list({ signal: controller.signal }).then((data) => {
      if (controller.signal.aborted) return
      const presets = data.voices?.map((id) => ({ id, name: id })) ?? defaultOptions
      setVoices({ user: currentUser, options: [...presets, ...(data.cloned || [])] })
    }).catch(() => { /* mantém os presets se o provedor estiver indisponível */ })
    return () => controller.abort()
  }, [currentUser])

  function addVoice(voice) {
    setVoices((current) => {
      const list = current && current.user === currentUser ? current.options : defaultOptions
      if (list.some((item) => item.id === voice.id)) return current
      return { user: currentUser, options: [...list, { id: voice.id, name: voice.name }] }
    })
  }

  function removeVoice(id) {
    setVoices((current) => current && current.user === currentUser
      ? { user: currentUser, options: current.options.filter((item) => item.id !== id) } : current)
  }

  return { options, addVoice, removeVoice }
}
