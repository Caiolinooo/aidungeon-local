import { useState } from 'react'
import { downloadJson, exportWorldV38 } from '../api/scenarioDrafts.js'
import { EXPORT_EXCLUDES, EXPORT_INCLUDES, exportSummary, fileSlug } from './voyageFileImport.js'

// Botão "Baixar no formato V38" de um cenário, com o que vai e o que não vai.
export default function WorldExportV38({ scenarioId, title = '', className = '' }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [report, setReport] = useState(null)

  async function download() {
    setBusy(true); setError(''); setReport(null)
    try {
      const res = await exportWorldV38(scenarioId)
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
    <p className="text-xs text-zinc-500">{EXPORT_INCLUDES} {EXPORT_EXCLUDES}</p>
    {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
    {report && <ul role="status" className="text-xs text-zinc-300">
      {exportSummary(report).map((line, i) => <li key={i} className="break-words">{line}</li>)}
    </ul>}
  </div>
}
