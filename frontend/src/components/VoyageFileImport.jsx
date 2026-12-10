import { useState } from 'react'
import { Link } from 'react-router-dom'
import { request } from '../api.js'
import { parseWorldFile, preservedRows, skippedRows } from './voyageFileImport.js'

const BASE = '/scenarios/world/import-file'

function List({ title, rows, empty }) {
  return <div>
    <h4 className="text-sm font-semibold">{title}</h4>
    {rows.length ? <ul className="text-sm text-zinc-300">
      {rows.map((row, i) => <li key={i + ':' + row.key}>{row.label}{row.n != null && <>: {row.n}</>}</li>)}
    </ul> : <p className="text-sm text-zinc-500">{empty}</p>}
  </div>
}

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

  const ignored = (report?.ignored_sections || []).map(key => ({ key, label: key }))
  return <details className="rounded-xl border border-zinc-800 p-4" data-testid="voyage-file-import">
    <summary className="cursor-pointer font-semibold">Importar arquivo JSON de mundo do Voyage</summary>
    <p className="my-2 text-sm text-zinc-400">
      Escolha um JSON de mundo (V38) do seu computador. Ele é lido aqui, sem chave e sem internet,
      e vira um cenário novo e editável. Nada existente é alterado.
    </p>
    <input key={created?.id || 'pick'} type="file" accept=".json,application/json" disabled={busy} onChange={pick}
      aria-label="Arquivo JSON do mundo" data-testid="voyage-file-input" />
    {busy && <p role="status">Lendo {fileName}…</p>}
    {error && <p role="alert" className="text-red-400">{error}</p>}
    {report && !created && <div className="mt-3 space-y-3" data-testid="voyage-file-report">
      <p><strong>{report.title || fileName}</strong>
        {report.final_title && report.final_title !== report.title && <> → será criado como <strong>{report.final_title}</strong></>}
      </p>
      {report.errors.length > 0 && <div role="alert" className="text-red-400">
        <h4 className="text-sm font-semibold">Erros de validação</h4>
        <ul className="text-sm">{report.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>
      </div>}
      {report.ok && <>
        <List title="O que será preservado" rows={preservedRows(report)} empty="Nada reconhecido." />
        <List title="Itens que o adaptador não importa" rows={skippedRows(report)} empty="Nenhum." />
        <List title="Seções que ficam só no JSON integral" rows={ignored} empty="Nenhuma." />
        {report.duplicates.length > 0 && <List title="Nomes repetidos"
          rows={report.duplicates.map(d => ({ key: d, label: d }))} />}
        {report.warnings.length > 0 && <List title="Avisos"
          rows={report.warnings.map(w => ({ key: w, label: w }))} />}
        <button disabled={busy || !worldDoc} onClick={confirm} data-testid="voyage-file-confirm">
          Criar cenário local editável
        </button>
      </>}
    </div>}
    {created && <div className="mt-3" role="status">
      <p>Cenário <strong>{created.final_title}</strong> criado.</p>
      <Link className="mr-4 text-emerald-400" to={'/scenarios/' + created.id + '/edit'}>Abrir no editor</Link>
      <Link className="text-emerald-400" to={'/?scenario=' + created.id}>Escolher personagem e jogar</Link>
    </div>}
  </details>
}
