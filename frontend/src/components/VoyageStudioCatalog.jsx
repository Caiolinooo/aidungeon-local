import { useState } from 'react'
import { Link } from 'react-router-dom'
import { request } from '../api.js'
import VoyageKey from './VoyageKey.jsx'
import VoyageImportReport from './VoyageImportReport.jsx'
import WorldExportV38 from './WorldExportV38.jsx'

export default function VoyageStudioCatalog() {
  const [hasKey, setHasKey] = useState(false)
  const [pageSize, setPageSize] = useState(0)
  const [page, setPage] = useState(0)
  const [rows, setRows] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [imported, setImported] = useState(null)
  // Prévia do mundo escolhido: o mesmo relatório do arquivo local, antes de criar.
  const [preview, setPreview] = useState(null)
  const base = '/scenarios/creator/voyage/worlds'
  // O servidor usa a chave que o usuário salvou.
  const headers = {}

  async function run(fn) {
    setBusy(true)
    setError('')
    try { await fn() } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  function load(index) {
    return run(async () => {
      const result = await request(base + '?page=' + index, { headers })
      if (index === 0) setPageSize(result.worlds.length)
      setRows(result)
      setPage(index)
    })
  }
  function download(id) {
    return run(async () => {
      const data = await request(base + '/' + encodeURIComponent(id), { headers })
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
      const a = document.createElement('a')
      a.href = url
      a.download = 'voyage-' + id + '.json'
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    })
  }
  return <details className="rounded-xl border border-zinc-800 p-4">
    <summary className="cursor-pointer font-semibold">Meus mundos do Voyage Studio</summary>
    <div className="my-2">
      <VoyageKey onChange={state => {
        setHasKey(Boolean(state?.saved)); setRows(null); setImported(null); setPreview(null)
      }} />
    </div>
    <button disabled={busy || !hasKey} onClick={() => load(0)}>Consultar meus mundos</button>
    {busy && <p role="status">Consultando…</p>}
    {error && <p role="alert">{error}</p>}
    {rows && <p>{rows.total} mundo(s) na conta · Página {page + 1}</p>}
    {rows?.worlds.map(w => <div key={w.id} className="my-2 flex flex-wrap items-center gap-3">
      <strong>{w.title}</strong>
      <button disabled={busy} onClick={() => download(w.id)}>Baixar JSON integral</button>
      <button disabled={busy} onClick={() => run(async () => {
        setImported(null)
        setPreview({ id: w.id, report: await request(base + '/' + encodeURIComponent(w.id) + '/import/preview', { method: 'POST', headers }) })
      })}>Ver o que entra e criar cenário</button>
    </div>)}
    {rows && <div className="flex gap-4">
      {page > 0 && <button disabled={busy} onClick={() => load(page - 1)}>Anterior</button>}
      {rows.worlds.length > 0 && page * pageSize + rows.worlds.length < rows.total && <button disabled={busy} onClick={() => load(page + 1)}>Próxima</button>}
    </div>}
    {preview && !imported && <VoyageImportReport report={preview.report}>
      <button disabled={busy} onClick={() => run(async () => {
        setImported(await request(base + '/' + encodeURIComponent(preview.id) + '/import', { method: 'POST', headers }))
        setPreview(null)
      })}>Criar cenário local editável</button>
    </VoyageImportReport>}
    {imported && <div className="mt-3 space-y-3" role="status">
      <p>Cenário <strong>{imported.final_title}</strong> criado.</p>
      <p>
        <Link className="mr-4 text-emerald-400" to={'/?scenario=' + imported.id}>Escolher personagem e jogar</Link>
        <Link className="text-emerald-400" to={'/scenarios/' + imported.id + '/edit'}>Abrir cenário adaptado</Link>
      </p>
      <WorldExportV38 scenarioId={imported.id} title={imported.final_title} />
    </div>}
  </details>
}
