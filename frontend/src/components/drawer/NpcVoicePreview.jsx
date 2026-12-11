import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { emotionForLine } from '../../ttsText.js'
import { useToast } from '../Toast.jsx'
import { applyVoiceOutput } from '../../voiceOutput.js'

// speed: velocidade da voz do mundo escolhida (1 sem ela).
export default function NpcVoicePreview({ voice, name, description, adventureId, speed = 1 }) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const requestRef = useRef(null)
  const audioRef = useRef(null)

  function stopAudio() {
    const audio = audioRef.current
    if (!audio) return
    audio.onended = null
    audio.pause()
    URL.revokeObjectURL(audio.src)
    audioRef.current = null
  }

  useEffect(() => {
    setBusy(false)
    return () => {
      requestRef.current?.abort()
      stopAudio()
    }
  }, [voice, adventureId])

  async function preview() {
    stopAudio()
    const controller = new AbortController()
    requestRef.current = controller
    setBusy(true)
    try {
      const text = description?.trim() || (name?.trim() ? `Olá, sou ${name.trim()}.` : 'Olá, viajante.')
      const line = (text.match(/^[\s\S]{1,200}?[.!?](?:\s|$)/)?.[0] || text.slice(0, 200)).trim()
      const blob = await api.voice.tts(line, voice, { adventureId, emotion: emotionForLine(line), signal: controller.signal })
      if (controller.signal.aborted) return
      const audio = applyVoiceOutput(new Audio(URL.createObjectURL(blob)), speed)
      audioRef.current = audio
      audio.onended = stopAudio
      await audio.play()
    } catch (err) {
      if (!controller.signal.aborted) {
        stopAudio()
        toast(err.message)
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return (
    <button type="button" onClick={preview} disabled={!voice || busy}
      title="Ouvir esta voz" aria-label="Ouvir esta voz"
      className="rounded-md border border-subtle px-2 py-1 text-xs text-secondary hover:bg-elevated disabled:opacity-40">
      {busy ? '…' : '▶'}
    </button>
  )
}
