import { useState } from 'react'

import { checkScenario } from '../api/studio.js'
import { checkView } from './studioExtras.js'

const BTN = 'rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50'
const TONE = { ok: 'text-emerald-400', warn: 'text-amber-400', danger: 'text-red-400' }

/**
 * Conferência do cenário salvo por etapa. No rascunho, o que falta para
 * publicar aparece como aviso; na etapa de publicação, vira bloqueio (o mesmo
 * que o servidor aplica quando alguém publica).
 */
export default function PublishCheck({ scenarioId }) {
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const run = async (stage) => {
    setBusy(true)
    setError('')
    try {
      setResult(await checkScenario(scenarioId, stage))
    } catch (err) {
      setResult(null)
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const view = checkView(result)
  return (
    <div className="mt-6 rounded-xl border border-zinc-800 p-4" data-testid="publish-check">
      <p className="text-sm font-semibold text-zinc-200">Conferência</p>
      <p className="mt-1 text-xs text-zinc-500">Confere o que está salvo. Publicar é recusado enquanto houver bloqueio.</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" disabled={busy} onClick={() => run('draft')} className={BTN}>Conferir rascunho</button>
        <button type="button" disabled={busy} onClick={() => run('publish')} className={BTN}>Conferir para publicar</button>
      </div>
      {error && <p role="alert" className="mt-2 break-words text-xs text-red-400">{error}</p>}
      {view && (
        <div className="mt-3 text-xs" aria-live="polite">
          <p className={`font-medium ${TONE[view.tone]}`}>{view.headline}</p>
          {view.errors.length > 0 && (
            <ul className="mt-2 flex list-disc flex-col gap-1 pl-4 text-red-400">
              {view.errors.map((text) => <li key={text} className="break-words">{text}</li>)}
            </ul>
          )}
          {view.warnings.length > 0 && (
            <ul className="mt-2 flex list-disc flex-col gap-1 pl-4 text-amber-400">
              {view.warnings.map((text) => <li key={text} className="break-words">{text}</li>)}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
