import { useEffect, useId, useRef, useState } from 'react'
import { request } from '../../api.js'
import { chatBlocks, chatKeySends } from '../sceneTalk.js'
import { chatStarters } from '../../api/narrator.js'
import { starterChips } from '../askNarrator.js'
import { createLineVoice } from '../../lineVoice.js'

// Conversa privada com um NPC (POST /cards/:id/chat). Não avança o turno: a
// troca vira memória "dialogue" do NPC, e o narrador a lê nos próximos turnos.
// Na gaveta abre por um botão; na cena (`embedded`) já abre pronta para escrever.
export default function NpcConversation({ adventureId, card, embedded = false }) {
  const [open, setOpen] = useState(embedded)
  const [lines, setLines] = useState([])
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  // Embutida, começa carregando: o foco automático no campo só vem depois do
  // histórico, quando a janela já guardou quem a abriu (para devolver o foco).
  const [loading, setLoading] = useState(embedded)
  const [error, setError] = useState('')
  const [starters, setStarters] = useState([])
  const retry = useRef(null)
  const logRef = useRef(null)
  const areaRef = useRef(null)
  const fieldId = useId()
  // Ouvir a resposta do NPC na voz do card (ou do narrador, sem voz no card).
  const [speaking, setSpeaking] = useState(null)
  const voiceRef = useRef(null)
  useEffect(() => {
    const voice = createLineVoice({
      adventureId,
      onState: (state, key) => setSpeaking(state === 'idle' ? null : { key, state }),
      onError: (err) => setError(err?.message || 'A voz não respondeu.'),
    })
    voiceRef.current = voice
    return () => voice.stop()
  }, [adventureId, card.id])

  useEffect(() => {
    if (!open) return
    let active = true
    setLoading(true)
    setError('')
    request('/adventures/' + adventureId + '/cards/' + card.id + '/chat').then(data => {
      if (active) setLines(Array.isArray(data?.lines) ? data.lines : [])
    }).catch(err => { if (active) setError(err.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [open, adventureId, card.id])

  // Frases de abertura: três sugestões ao abrir. Só preenchem o campo.
  useEffect(() => {
    if (!open) return undefined
    const ctrl = new AbortController()
    setStarters([])
    chatStarters(adventureId, card.id, { signal: ctrl.signal })
      .then((data) => setStarters(starterChips(data?.starters)))
      .catch(() => {})
    return () => ctrl.abort()
  }, [open, adventureId, card.id])

  useEffect(() => {
    const el = logRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [lines, busy])

  useEffect(() => {
    if (embedded && open && !loading && !busy) areaRef.current?.focus()
  }, [embedded, open, loading, busy])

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
    } catch (err) {
      setError(err.status >= 500
        ? 'O narrador não conseguiu responder agora. Sua mensagem continua no campo de texto.'
        : err.message)
    }
    finally { setBusy(false) }
  }

  const blocks = chatBlocks(lines, card.title)
  const body = <div className={embedded ? 'space-y-3' : 'mt-2 space-y-2'}>
    <div
      ref={logRef}
      role="log"
      aria-live="polite"
      aria-label={`Conversa com ${card.title}`}
      className={embedded ? 'max-h-[min(45dvh,22rem)] space-y-2 overflow-y-auto pr-1' : 'space-y-2'}
    >
      {loading && <p className="text-xs text-muted">Abrindo a conversa…</p>}
      {!loading && blocks.length === 0 && !error && (
        <p className="text-xs text-muted">Ainda não conversaram em particular. Diga algo; a história não avança.</p>
      )}
      {blocks.map((block, i) => (
        <div key={i} className={block.npc ? 'border-l-2 border-accent-pri/70 pl-3' : 'pl-3 text-secondary'}>
          {block.speaker && (
            <p className="text-[10px] font-semibold uppercase tracking-wide text-accent-pri">{block.speaker}</p>
          )}
          <p className="whitespace-pre-line text-sm text-primary">{block.text}</p>
          {block.npc && (
            <button
              type="button"
              onClick={() => (speaking?.key === i
                ? voiceRef.current?.stop()
                : voiceRef.current?.speak(block.text, { voice: card.voice || null, speed: card.voice_speed, key: i }))}
              aria-label={speaking?.key === i ? `Parar a voz de ${card.title}` : `Ouvir ${card.title}`}
              className="mt-1 inline-flex min-h-8 items-center rounded px-1.5 text-[11px] text-muted hover:bg-elevated hover:text-primary"
            >
              {speaking?.key === i ? (speaking.state === 'loading' ? 'Preparando a voz…' : '■ Parar') : '▶ Ouvir'}
            </button>
          )}
        </div>
      ))}
      {busy && <p className="pl-3 text-xs text-muted" role="status">{card.title} está pensando…</p>}
    </div>
    {error && <p role="alert" className="text-sm text-danger-300">{error}</p>}
    {starters.length > 0 && !message.trim() && !busy && (
      <div className="flex flex-wrap gap-1.5" aria-label="Sugestões para começar a conversa">
        {starters.map((line) => (
          <button
            key={line}
            type="button"
            title="Preenche o campo; você ainda pode editar antes de enviar"
            onClick={() => { setMessage(line); areaRef.current?.focus() }}
            className="min-h-9 rounded-full border border-subtle bg-surface px-3 py-1 text-left text-xs text-secondary hover:border-accent-pri/60 hover:text-primary"
          >
            {line}
          </button>
        ))}
      </div>
    )}
    <label htmlFor={fieldId} className="sr-only">Mensagem a {card.title}</label>
    <textarea id={fieldId} ref={areaRef}
      className="w-full rounded border border-subtle bg-surface p-2 text-sm text-primary outline-none focus:border-accent-pri"
      rows={embedded ? 2 : 3} maxLength={1400} disabled={busy} value={message}
      placeholder={`O que você diz a ${card.title}?`}
      onChange={e => setMessage(e.target.value)}
      onKeyDown={e => {
        if (!chatKeySends({ key: e.key, shiftKey: e.shiftKey, isComposing: e.nativeEvent?.isComposing, keyCode: e.nativeEvent?.keyCode })) return
        e.preventDefault()
        send()
      }} />
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-[11px] text-muted">Enter envia · Shift+Enter quebra a linha · não gasta turno</p>
      <button type="button" disabled={busy || loading || !message.trim()} onClick={send}
        className="min-h-11 rounded-full bg-accent-pri px-4 text-sm font-semibold text-canvas disabled:opacity-50 sm:min-h-9">
        {busy ? 'Aguardando resposta…' : 'Enviar'}
      </button>
    </div>
  </div>

  if (embedded) return body
  return <section className="my-2 rounded border border-subtle p-2">
    <button type="button" disabled={busy} aria-expanded={open} onClick={() => setOpen(!open)}>
      Conversar com {card.title} sem avançar o turno
    </button>
    {open && body}
  </section>
}
