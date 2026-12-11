import { useEffect, useId, useRef, useState } from 'react'
import { askNarrator } from '../api/narrator.js'
import { chatKeySends } from './sceneTalk.js'
import {
  ASK_EXAMPLES, ASK_MAX_QUESTION, askHistory, askQuestion, askSession, rememberExchange,
} from './askNarrator.js'

// Pergunta ao narrador fora da ficção: regras, mundo, o que já aconteceu.
// Não é um turno e nada fica gravado; a troca dura esta sessão do navegador.
export default function AskNarrator({ adventureId, autoFocus = true }) {
  const [exchanges, setExchanges] = useState(() => askSession(adventureId))
  const [text, setText] = useState('')
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const logRef = useRef(null)
  const areaRef = useRef(null)
  const fieldId = useId()
  const busy = pending !== ''

  useEffect(() => { setExchanges(askSession(adventureId)) }, [adventureId])
  useEffect(() => {
    const el = logRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [exchanges, pending])
  useEffect(() => {
    if (autoFocus && !busy) areaRef.current?.focus()
  }, [autoFocus, busy])

  async function send(raw = text) {
    const question = askQuestion(raw)
    if (busy || !question) return
    setPending(question)
    setError('')
    try {
      const data = await askNarrator(adventureId, question, askHistory(exchanges))
      setExchanges(rememberExchange(adventureId, question, data?.answer))
      setText('')
    } catch (err) {
      setText(question)
      setError(err.status >= 500
        ? 'O narrador não conseguiu responder agora. A pergunta continua no campo.'
        : err.message)
    } finally {
      setPending('')
    }
  }

  return (
    <div className="space-y-3">
      <p className="text-xs text-muted">
        Fora da história: pergunte sobre as regras, o mundo ou o que já aconteceu. Não gasta
        turno, não muda a cena e fica só nesta sessão.
      </p>
      <div
        ref={logRef}
        role="log"
        aria-live="polite"
        aria-label="Perguntas ao narrador"
        className="max-h-[min(45dvh,22rem)] space-y-3 overflow-y-auto pr-1"
      >
        {exchanges.length === 0 && !busy && (
          <div className="flex flex-wrap gap-1.5">
            {ASK_EXAMPLES.map((example) => (
              <button
                key={example}
                type="button"
                onClick={() => { setText(example); areaRef.current?.focus() }}
                className="min-h-9 rounded-full border border-subtle bg-surface px-3 text-left text-xs text-secondary hover:border-accent-pri/60 hover:text-primary"
              >
                {example}
              </button>
            ))}
          </div>
        )}
        {exchanges.map((row, index) => (
          <div key={index} className="space-y-1">
            <p className="pl-3 text-sm text-secondary">
              <span className="block text-[10px] font-semibold uppercase tracking-wide text-muted">Você</span>
              {row.question}
            </p>
            <div className="border-l-2 border-accent-pri/70 pl-3">
              <p className="text-[10px] font-semibold uppercase tracking-wide text-accent-pri">Narrador</p>
              <p className="whitespace-pre-line text-sm text-primary">{row.answer}</p>
            </div>
          </div>
        ))}
        {busy && (
          <div className="space-y-1">
            <p className="pl-3 text-sm text-secondary">{pending}</p>
            <p className="pl-3 text-xs text-muted" role="status">O narrador está pensando…</p>
          </div>
        )}
      </div>
      {error && <p role="alert" className="text-sm text-danger-300">{error}</p>}
      <label htmlFor={fieldId} className="sr-only">Pergunta ao narrador</label>
      <textarea
        id={fieldId}
        ref={areaRef}
        rows={2}
        maxLength={ASK_MAX_QUESTION}
        disabled={busy}
        value={text}
        placeholder="O que você quer saber?"
        className="w-full rounded border border-subtle bg-surface p-2 text-sm text-primary outline-none focus:border-accent-pri"
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (!chatKeySends({ key: event.key, shiftKey: event.shiftKey, isComposing: event.nativeEvent?.isComposing, keyCode: event.nativeEvent?.keyCode })) return
          event.preventDefault()
          send()
        }}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] text-muted">Enter envia · Shift+Enter quebra a linha · não gasta turno</p>
        <button
          type="button"
          disabled={busy || !askQuestion(text)}
          onClick={() => send()}
          className="min-h-11 rounded-full bg-accent-pri px-4 text-sm font-semibold text-canvas disabled:opacity-50 sm:min-h-9"
        >
          {busy ? 'Aguardando resposta…' : 'Perguntar'}
        </button>
      </div>
    </div>
  )
}
