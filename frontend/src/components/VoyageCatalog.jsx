import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import PublicWorldSetup from './PublicWorldSetup.jsx'
import { api, request } from '../api.js'

export default function VoyageCatalog() {
  const navigate = useNavigate()
  const [result, setResult] = useState(null)
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function load(target) {
    setBusy(true)
    setError('')
    try {
      const data = await request('/publications/voyage/worlds?page=' + target)
      setResult(data)
      setPage(target)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  useEffect(() => {
    if (!open || busy || !result) return
    const timer = setInterval(() => { if (!document.hidden) load(page) }, 60000)
    return () => clearInterval(timer)
  }, [open, busy, page, result])

  async function importPremise(world, generate = false) {
    setBusy(true)
    setError('')
    try {
      const scenario = generate ? await request('/scenarios/world/generate', {
        method: 'POST', body: { title: world.title, description: world.description, source: world.url },
      }) : await api.createScenario({
        title: world.title,
        description: [world.description, world.url].filter(Boolean).join('\n\n'),
        plot_essentials: world.description,
        tags: ['Voyage'],
      })
      navigate('/scenarios/' + scenario.id + '/edit')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return (
    <details className="rounded-xl border border-zinc-800 p-4" onToggle={e => {
      setOpen(e.currentTarget.open)
      if (e.currentTarget.open && !result && !busy) load(1)
    }}>
      <summary className="cursor-pointer font-semibold">Mundos do Voyage</summary>
      <p className="my-2 text-sm text-zinc-400">A importação cria um cenário editável com a sinopse pública e o link de origem.</p>
      <div className="flex gap-4">
        <button disabled={busy || page === 1} onClick={() => load(page - 1)}>Anterior</button>
        <button disabled={busy} onClick={() => load(page)}>Atualizar página {page}</button>
        <button disabled={busy || !result?.next} onClick={() => load(page + 1)}>Próxima</button>
      </div>
      {busy && <p role="status">Carregando…</p>}
      {error && <p role="alert">{error}</p>}
      <ul className="mt-3 max-h-96 divide-y divide-zinc-800 overflow-y-auto">
        {result?.worlds.map(world => <li key={world.url} className="py-3">
          <a href={world.url} target="_blank" rel="noreferrer" className="font-semibold hover:underline">{world.title}</a>
          <span className="ml-2 text-xs">{world.rating}</span>
          <p className="text-sm text-zinc-400">{world.description}</p>
          <button disabled={busy} className="text-sm text-emerald-400" onClick={() => importPremise(world)}>Importar premissa</button>
          <button disabled={busy} className="ml-4 text-sm text-emerald-400" onClick={() => importPremise(world, true)}>Gerar mundo jogável</button>
          <PublicWorldSetup world={world} />
        </li>)}
      </ul>
    </details>
  )
}
