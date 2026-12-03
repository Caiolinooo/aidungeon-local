import { useEffect, useRef, useState } from 'react'
import { request } from '../../api.js'

export default function NpcConversation({ adventureId, card }) {
  const [open, setOpen] = useState(false)
  const [lines, setLines] = useState([])
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const retry = useRef(null)

  useEffect(() => {
    if (!open) return
    let active = true
    setLoading(true)
    request('/adventures/' + adventureId + '/cards/' + card.id + '/chat').then(data => {
      if (active) setLines(data.lines)
    }).catch(err => { if (active) setError(err.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [open, adventureId, card.id])

  async function send() {
    if (busy || loading || !message.trim()) return
    setBusy(true)
    setError('')
    try {
      if (retry.current?.text !== message) {
        const id = Array.from(crypto.getRandomValues(new Uint8Array(16)),
          byte => byte.toString(16).padStart(2, '0')).join('')
        retry.current = { text: message, request_id: id }
      }
      const data = await request('/adventures/' + adventureId + '/cards/' + card.id + '/chat', {
        method: 'POST', body: retry.current,
      })
      setLines(previous => [...previous, data.text])
      setMessage('')
      retry.current = null
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return <section className="my-2 rounded border border-subtle p-2">
    <button type="button" disabled={busy} aria-expanded={open} onClick={() => setOpen(!open)}>
      Conversar com {card.title} sem avançar o turno
    </button>
    {open && <div className="mt-2 space-y-2">
      {lines.map((line, i) => <p key={i} className="whitespace-pre-line text-sm">{line}</p>)}
      {error && <p role="alert">{error}</p>}
      <textarea aria-label="Mensagem ao personagem" className="w-full rounded bg-surface p-2"
        maxLength={1400} disabled={busy} value={message} onChange={e => setMessage(e.target.value)} />
      <button type="button" disabled={busy || loading || !message.trim()} onClick={send}>
        {busy ? 'Aguardando resposta…' : 'Enviar'}
      </button>
    </div>}
  </section>
}
