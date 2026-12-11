import { useEffect, useRef, useState } from 'react'

import { getScenarioNotes, putScenarioNotes } from '../api/studio.js'
import { saveLabel } from './worldEntities.js'

const TONE = { ok: 'text-emerald-400', busy: 'text-zinc-400', warn: 'text-amber-400', danger: 'text-red-400' }

/**
 * Bloco de notas particular do autor. Fica só no servidor, junto do cenário:
 * não vai para a exportação, para a publicação nem para o narrador.
 */
export default function ScenarioNotes({ scenarioId }) {
  const [open, setOpen] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [text, setText] = useState('')
  const [saved, setSaved] = useState('')
  const [max, setMax] = useState(20000)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const latest = useRef('')
  latest.current = text

  useEffect(() => {
    if (!open || loaded) return undefined
    let alive = true
    getScenarioNotes(scenarioId)
      .then((data) => {
        if (!alive) return
        setText(data.notes || '')
        setSaved(data.notes || '')
        setMax(data.max_chars || 20000)
        setLoaded(true)
      })
      .catch((err) => { if (alive) setError(err.message) })
    return () => { alive = false }
  }, [open, loaded, scenarioId])

  const dirty = loaded && text !== saved
  useEffect(() => {
    if (!dirty || saving) return undefined
    const timer = setTimeout(async () => {
      const sent = latest.current
      setSaving(true)
      try {
        await putScenarioNotes(scenarioId, sent)
        setSaved(sent)
        setError('')
      } catch (err) {
        setError(err.message)
      } finally {
        setSaving(false)
      }
    }, 1200)
    return () => clearTimeout(timer)
  }, [text, dirty, saving, scenarioId])

  const status = saveLabel({ dirty, saving, error })
  return (
    <div className="mt-6 rounded-xl border border-zinc-800 p-4" data-testid="scenario-notes">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center justify-between text-left text-sm font-semibold text-zinc-200"
      >
        Bloco de notas
        <span className="text-xs text-zinc-500">{open ? 'fechar' : 'abrir'}</span>
      </button>
      {open && (
        <div className="mt-3 flex flex-col gap-2">
          <p className="text-xs text-zinc-500">Só você vê. Não entra na exportação, na publicação nem no que o narrador lê.</p>
          <textarea
            value={text}
            onChange={(event) => setText(event.target.value)}
            disabled={!loaded}
            rows={8}
            maxLength={max}
            aria-label="Notas do autor"
            placeholder="Ideias, pendências, segredos que ainda não entraram no mundo."
            className="w-full rounded-lg border border-zinc-700 bg-zinc-900 p-3 text-sm text-zinc-200 outline-none focus:border-emerald-600"
          />
          {loaded && <span className={`break-words text-xs ${TONE[status.tone]}`} aria-live="polite">{status.text}</span>}
          {!loaded && error && <p role="alert" className="text-xs text-red-400">{error}</p>}
        </div>
      )}
    </div>
  )
}
