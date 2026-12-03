import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { api, request } from '../api.js'
import PublicWorldSetup from '../components/PublicWorldSetup.jsx'
import VoyageBrowser, { DetailDialog } from '../components/VoyageBrowser.jsx'

function WorldDialog({ world, labels, onClose, onGenre }) {
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function importPremise(generate) {
    setBusy(true)
    setError('')
    try {
      const scenario = generate
        ? await request('/scenarios/world/generate', {
          method: 'POST',
          body: { title: world.title, description: world.description, source: world.url },
        })
        : await api.createScenario({
          title: world.title,
          description: [world.description, world.url].filter(Boolean).join('\n\n'),
          plot_essentials: world.description,
          tags: ['Voyage'],
        })
      navigate('/scenarios/' + scenario.id + '/edit')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <DetailDialog item={world} label={world.title} onClose={onClose} testId="voyage-world-dialog">
      <div className="flex flex-wrap gap-1">
        {world.genres.map((genre) => (
          <button
            key={genre}
            onClick={() => onGenre(genre)}
            className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-300 hover:border-emerald-600 hover:text-emerald-300"
          >
            {labels[genre] || genre}
          </button>
        ))}
      </div>
      <p className="whitespace-pre-line text-sm text-zinc-300">
        {world.description || 'Este mundo não tem sinopse pública.'}
      </p>
      <p className="text-xs text-zinc-500">
        O catálogo público mostra só o começo da sinopse. O mundo completo fica no Voyage.
      </p>
      <div className="flex flex-wrap gap-2">
        <button
          disabled={busy}
          onClick={() => importPremise(true)}
          className="rounded-lg bg-emerald-600 px-3 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          {busy ? 'Aguarde…' : 'Gerar mundo jogável'}
        </button>
        <button
          disabled={busy}
          onClick={() => importPremise(false)}
          className="rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:border-emerald-600 disabled:opacity-50"
        >
          Importar premissa
        </button>
        <a
          href={world.url}
          target="_blank"
          rel="noreferrer"
          className="rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:border-emerald-600"
        >
          Abrir no Voyage ↗
        </a>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <PublicWorldSetup world={world} />
    </DetailDialog>
  )
}

const TEXTS = {
  unit: ['mundo', 'mundos'],
  groupNote: 'O Voyage não publica gêneros: estes são deduzidos do título e da sinopse, e um mundo pode aparecer em mais de um.',
}

export default function VoyageWorlds() {
  return (
    <div className="mx-auto flex h-full max-w-6xl flex-col gap-4 overflow-y-auto px-4 py-8 text-zinc-100">
      <div>
        <Link to="/catalog" className="text-sm text-emerald-400 hover:underline">← Catálogo</Link>
        <h1 className="mt-2 text-2xl font-bold">Mundos do Voyage</h1>
      </div>
      <VoyageBrowser
        base="/publications/voyage"
        texts={TEXTS}
        renderDialog={(world, { labels, close, pickGroup }) => (
          <WorldDialog world={world} labels={labels} onClose={close} onGenre={pickGroup} />
        )}
      />
    </div>
  )
}
