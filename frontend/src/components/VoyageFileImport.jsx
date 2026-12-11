import { useState } from 'react'
import { Link } from 'react-router-dom'
import { request } from '../api.js'
import { parseWorldFile } from './voyageFileImport.js'
import VoyageImportReport from './VoyageImportReport.jsx'
import WorldExportV38 from './WorldExportV38.jsx'

const BASE = '/scenarios/world/import-file'

// Arquivo JSON do Voyage → prévia → cenário novo. Sem chave e sem rede externa.
export default function VoyageFileImport() {
  const [fileName, setFileName] = useState('')
  const [worldDoc, setWorldDoc] = useState(null)
  const [report, setReport] = useState(null)
  const [created, setCreated] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function pick(event) {
    const file = event.target.files?.[0]
    setReport(null); setCreated(null); setWorldDoc(null); setError('')
    if (!file) return
    setFileName(file.name)
    const parsed = parseWorldFile(await file.text(), file.size)
    if (parsed.error) { setError(parsed.error); return }
    setBusy(true)
    try {
      setReport(await request(BASE + '/preview', { method: 'POST', body: { document: parsed.document } }))
      setWorldDoc(parsed.document)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  async function confirm() {
    setBusy(true); setError('')
    try {
      setCreated(await request(BASE, { method: 'POST', body: { document: worldDoc } }))
      setWorldDoc(null)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return <details className="rounded-xl border border-zinc-800 p-4" data-testid="voyage-file-import">
    <summary className="cursor-pointer font-semibold">Importar arquivo JSON de mundo do Voyage</summary>
    <p className="my-2 text-sm text-zinc-400">
      Escolha um JSON de mundo (V38) do seu computador. Ele é lido aqui, sem chave e sem internet,
      e vira um cenário novo e editável. Nada existente é alterado. Para baixar de volta no formato V38,
      use o botão que aparece depois de importar ou o do editor do mundo de qualquer cenário seu.
    </p>
    <input key={created?.id || 'pick'} type="file" accept=".json,application/json" disabled={busy} onChange={pick}
      aria-label="Arquivo JSON do mundo" data-testid="voyage-file-input" className="max-w-full" />
    {busy && <p role="status">Lendo {fileName}…</p>}
    {error && <p role="alert" className="text-red-400">{error}</p>}
    {report && !created && <VoyageImportReport report={report} fallbackTitle={fileName}>
      <button disabled={busy || !worldDoc} onClick={confirm} data-testid="voyage-file-confirm">
        Criar cenário local editável
      </button>
    </VoyageImportReport>}
    {created && <div className="mt-3 space-y-3" role="status">
      <p>Cenário <strong>{created.final_title}</strong> criado.</p>
      <p>
        <Link className="mr-4 text-emerald-400" to={'/scenarios/' + created.id + '/edit'}>Abrir no editor</Link>
        <Link className="text-emerald-400" to={'/?scenario=' + created.id}>Escolher personagem e jogar</Link>
      </p>
      <WorldExportV38 scenarioId={created.id} title={created.final_title} />
    </div>}
  </details>
}
