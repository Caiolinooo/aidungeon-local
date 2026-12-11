import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import {
  listScenarioMods, previewScenarioMod, removeScenarioMod, reorderScenarioMods, rollbackScenarioMod,
  updateScenarioMod,
} from '../api/mods.js'
import { contentChips, movedOrder } from './modContents.js'
import ModPreview from './ModPreview.jsx'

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

  // Prévia da troca de versão: { preview, versionId }.
  const [pending, setPending] = useState(null)

  async function change(operation) {
    setBusy(true)
    setError('')
    try {
      const data = await operation()
      setMods(data.mods || [])
      onChange?.()
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  const remove = (versionId) => change(() => removeScenarioMod(scenarioId, versionId))
  function move(index, delta) {
    const ids = mods.map((mod) => mod.mod_version_id)
    const order = movedOrder(ids, index, delta)
    if (order !== ids) change(() => reorderScenarioMods(scenarioId, order))
  }
  async function review(mod) {
    setBusy(true)
    setError('')
    try {
      setPending({ preview: await previewScenarioMod(scenarioId, mod.update.mod_version_id), versionId: mod.mod_version_id })
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }

  return (
    <section className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="scenario-mods">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-sm font-semibold">Mods deste mundo{mods ? ` (${mods.length})` : ''}</h2>
        <Link to="/catalog/mods" className="text-sm text-emerald-400 hover:underline">Adicionar mods →</Link>
      </div>
      <p className="mt-1 text-xs text-zinc-500">
        Toda aventura criada deste mundo já nasce com estes mods instalados.
      </p>
      {error && <p role="alert" className="mt-2 text-sm text-red-400">{error}</p>}
      {mods && mods.length === 0 && <p className="mt-2 text-sm text-zinc-500">Nenhum mod ligado.</p>}
      {pending && (
        <div className="mt-2">
          <ModPreview
            preview={pending.preview}
            busy={busy}
            confirmLabel="Atualizar"
            onCancel={() => setPending(null)}
            onConfirm={async () => {
              await change(() => updateScenarioMod(scenarioId, pending.versionId))
              setPending(null)
            }}
          />
        </div>
      )}
      <ul className="mt-2 flex flex-col gap-2">
        {(mods || []).map((mod, index) => (
          <li key={mod.mod_version_id} className="flex items-start justify-between gap-3 rounded-lg border border-zinc-800 p-3">
            <span className="min-w-0">
              <span className="block text-sm font-medium">
                {mod.title || 'Mod'}{mod.version ? ` · v${mod.version}` : ''}
                {mod.missing || mod.deleted ? ' (não está mais no catálogo)' : ''}
              </span>
              <span className="block text-xs text-zinc-500">{contentChips(mod.contents).join(' · ')}</span>
              {mod.description && <span className="mt-1 line-clamp-2 block text-xs text-zinc-400">{mod.description}</span>}
              <span className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
                {mod.update && (
                  <button type="button" disabled={busy} onClick={() => review(mod)}
                    className="text-xs text-emerald-400 hover:underline disabled:opacity-50">
                    Atualizar para a v{mod.update.version}
                  </button>
                )}
                {mod.previous && (
                  <button type="button" disabled={busy}
                    onClick={() => change(() => rollbackScenarioMod(scenarioId, mod.mod_version_id))}
                    className="text-xs text-amber-300 hover:underline disabled:opacity-50">
                    Voltar à versão anterior (v{mod.previous.version})
                  </button>
                )}
              </span>
            </span>
            <span className="flex shrink-0 items-center gap-1">
              <button type="button" disabled={busy || index === 0} onClick={() => move(index, -1)}
                aria-label={`Subir ${mod.title || 'mod'}`} title="Subir"
                className="rounded border border-zinc-700 px-1.5 text-xs text-zinc-300 disabled:opacity-30">↑</button>
              <button type="button" disabled={busy || index === mods.length - 1} onClick={() => move(index, 1)}
                aria-label={`Descer ${mod.title || 'mod'}`} title="Descer"
                className="rounded border border-zinc-700 px-1.5 text-xs text-zinc-300 disabled:opacity-30">↓</button>
              <button
                type="button"
                disabled={busy}
                onClick={() => remove(mod.mod_version_id)}
                className="ml-1 text-xs text-red-400 hover:underline disabled:opacity-50"
              >
                Desligar
              </button>
            </span>
          </li>
        ))}
      </ul>
      {mods && mods.length > 1 && (
        <p className="mt-2 text-xs text-zinc-500">Quando dois mods mexem na mesma coisa, vale o que está mais abaixo.</p>
      )}
    </section>
  )
}
