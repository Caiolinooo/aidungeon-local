import { useState } from 'react'
import { downloadJson, exportWorldV38 } from '../api/scenarioDrafts.js'
import { exportNote, exportSummary, fileSlug } from './voyageFileImport.js'

// Botão "Baixar no formato V38" de um cenário, com o que vai e o que não vai.
export default function WorldExportV38({ scenarioId, title = '', className = '' }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [report, setReport] = useState(null)
  // Seções que só existem aqui vão num bloco à parte; dá para deixar de fora.
  const [extension, setExtension] = useState(true)

  async function download() {
    setBusy(true); setError(''); setReport(null)
    try {
      const res = await exportWorldV38(scenarioId, { extension })
      const name = res.document?.world?.title || title
      downloadJson(`${fileSlug(name)}-v38.json`, res.document)
      setReport(res.report)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return <div className="space-y-1" data-testid="world-export-v38">
    <button type="button" disabled={busy || !scenarioId} onClick={download} className={className}>
      {busy ? 'Preparando…' : 'Baixar no formato V38'}
    </button>
    <label className="flex items-start gap-2 text-xs text-zinc-300">
      <input type="checkbox" className="mt-0.5 shrink-0" checked={extension} disabled={busy}
        onChange={(e) => { setExtension(e.target.checked); setReport(null) }} />
      <span>Incluir as seções próprias deste jogo</span>
    </label>
    <p className="text-xs text-zinc-500">{exportNote(extension)}</p>
    {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
    {report && <ul role="status" className="text-xs text-zinc-300">
      {exportSummary(report).map((line, i) => <li key={i} className="break-words">{line}</li>)}
    </ul>}
  </div>
}
