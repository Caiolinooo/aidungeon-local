import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { listScenarioMods, removeScenarioMod } from '../api/mods.js'
import { contentChips } from './modContents.js'

/** Mods ligados ao mundo: toda aventura criada dele já nasce com eles. */
export default function ScenarioMods({ scenarioId, onChange }) {
  const [mods, setMods] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(
    () => listScenarioMods(scenarioId).then((data) => setMods(data.mods || [])).catch((err) => setError(err.message)),
    [scenarioId],
  )
  useEffect(() => { load() }, [load])

  async function remove(versionId) {
    setBusy(true)
    setError('')
    try {
      const data = await removeScenarioMod(scenarioId, versionId)
      setMods(data.mods || [])
      onChange?.()
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }

  return (
    <section className="rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="scenario-mods">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-sm font-semibold">Mods deste mundo{mods ? ` (${mods.length})` : ''}</h2>
        <Link to="/catalog/mods" className="text-sm text-emerald-400 hover:underline">Adicionar mods →</Link>
      </div>
      <p className="mt-1 text-xs text-zinc-500">
        Toda aventura criada deste mundo já nasce com estes mods instalados.
      </p>
      {error && <p role="alert" className="mt-2 text-sm text-red-400">{error}</p>}
      {mods && mods.length === 0 && <p className="mt-2 text-sm text-zinc-500">Nenhum mod ligado.</p>}
      <ul className="mt-2 flex flex-col gap-2">
        {(mods || []).map((mod) => (
          <li key={mod.mod_version_id} className="flex items-start justify-between gap-3 rounded-lg border border-zinc-800 p-3">
            <span className="min-w-0">
              <span className="block text-sm font-medium">
                {mod.title || 'Mod'}{mod.missing ? ' (não está mais no catálogo)' : ''}
              </span>
              <span className="block text-xs text-zinc-500">{contentChips(mod.contents).join(' · ')}</span>
              {mod.description && <span className="mt-1 line-clamp-2 block text-xs text-zinc-400">{mod.description}</span>}
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={() => remove(mod.mod_version_id)}
              className="shrink-0 text-xs text-red-400 hover:underline disabled:opacity-50"
            >
              Desligar
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
