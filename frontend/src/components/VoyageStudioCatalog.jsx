import { useState } from 'react'
import { Link } from 'react-router-dom'
import { request } from '../api.js'

export default function VoyageStudioCatalog() {
  const [key, setKey] = useState('')
  const [pageSize, setPageSize] = useState(0)
  const [page, setPage] = useState(0)
  const [rows, setRows] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [imported, setImported] = useState(null)
  const base = '/scenarios/creator/voyage/worlds'
  const headers = { 'X-Voyage-Key': key.trim() }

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
    <label className="my-2 block">Chave da Creator API
      <input type="password" autoComplete="off" value={key} disabled={busy}
        className="ml-2 rounded bg-zinc-800 p-2" onChange={e => {
          setKey(e.target.value); setRows(null); setImported(null)
        }} />
    </label>
    <button disabled={busy || !key.trim()} onClick={() => load(0)}>Consultar meus mundos</button>
    {busy && <p role="status">Consultando…</p>}
    {error && <p role="alert">{error}</p>}
    {rows && <p>{rows.total} mundo(s) na conta · Página {page + 1}</p>}
    {rows?.worlds.map(w => <div key={w.id} className="my-2 flex flex-wrap items-center gap-3">
      <strong>{w.title}</strong>
      <button disabled={busy} onClick={() => download(w.id)}>Baixar JSON integral</button>
      <button disabled={busy} onClick={() => run(async () => {
        setImported(await request(base + '/' + encodeURIComponent(w.id) + '/import', { method: 'POST', headers }))
      })}>Criar cenário na biblioteca local</button>
    </div>)}
    {rows && <div className="flex gap-4">
      {page > 0 && <button disabled={busy} onClick={() => load(page - 1)}>Anterior</button>}
      {rows.worlds.length > 0 && page * pageSize + rows.worlds.length < rows.total && <button disabled={busy} onClick={() => load(page + 1)}>Próxima</button>}
    </div>}
    {imported && <div>
      <Link className="mr-4 text-emerald-400" to={'/?scenario=' + imported.id}>Escolher personagem e jogar</Link>
      <Link className="text-emerald-400" to={'/scenarios/' + imported.id + '/edit'}>Abrir cenário adaptado</Link>
      <p className="text-xs">A versão local adapta fichas, inícios, facções e itens às regras d20.
        Componentes disponíveis somente no JSON integral: {Object.keys(imported.skipped).join(', ') || 'nenhum'}.</p>
    </div>}
  </details>
}
