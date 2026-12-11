import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  downloadBlob, downloadScenarioPackageFile, importScenarioPackage, importScenarioPackageFile, listTrash,
  purgeScenario, restoreScenario,
} from '../api/scenarioDrafts.js'
import { useConfirm } from '../confirm.jsx'
import { PACKAGE_TEXT, importedNote, isZipPackage, packageWarnings } from './scenarioPackage.js'
import { fileSlug, parseWorldFile } from './voyageFileImport.js'

const BTN = 'rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50'

// Pacote nativo do cenário (baixar e importar) e a lixeira de cenários.
export default function ScenarioDraftTools({ scenarioId, title = '' }) {
  const navigate = useNavigate()
  const { ask, bar } = useConfirm()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [trash, setTrash] = useState(null)
  // Pacote importado com avisos: fica na tela até o autor abrir o cenário.
  const [imported, setImported] = useState(null)

  const run = async (fn) => {
    if (busy) return
    setBusy(true); setError(''); setNote('')
    try { await fn() } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  const loadTrash = () => listTrash().then(setTrash).catch((err) => setError(err.message))
  useEffect(() => { loadTrash() }, [])

  const download = () => run(async () => {
    downloadBlob(`${fileSlug(title, 'cenario')}.aidl-cenario.zip`, await downloadScenarioPackageFile(scenarioId))
  })
  const pick = (event) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    run(async () => {
      setImported(null)
      let made
      if (isZipPackage(file)) {
        made = await importScenarioPackageFile(file)
      } else {
        // Pacote JSON antigo, sem mídia.
        const parsed = parseWorldFile(await file.text(), file.size)
        if (parsed.error) throw new Error(parsed.error)
        made = await importScenarioPackage(parsed.document)
      }
      const warnings = packageWarnings(made)
      if (!warnings.length) return navigate(`/scenarios/${made.id}/edit`)
      setImported({ id: made.id, note: importedNote(made), warnings })
    })
  }
  const restore = (row) => run(async () => {
    await restoreScenario(row.id)
    setNote(`"${row.title}" voltou para a biblioteca.`)
    await loadTrash()
  })
  const purge = (row) => {
    if (!ask('purge-' + row.id, `Apagar "${row.title}" de vez? Não dá para desfazer.`)) return
    run(async () => {
      await purgeScenario(row.id)
      await loadTrash()
    })
  }

  const rows = trash?.scenarios || []
  return <div className="mt-6 rounded-xl border border-zinc-800 p-4" data-testid="scenario-draft-tools">
    <h3 className="text-sm font-semibold text-zinc-200">Pacote e lixeira</h3>
    <p className="mt-1 text-xs text-zinc-500">{PACKAGE_TEXT}</p>
    <div className="mt-2 flex flex-wrap items-center gap-2">
      {scenarioId && <button type="button" className={BTN} disabled={busy} onClick={download}>Baixar pacote do cenário</button>}
      <label className={`${BTN} cursor-pointer`}>
        Importar pacote
        <input type="file" accept=".zip,application/zip,.json,application/json" className="hidden" disabled={busy} onChange={pick}
          aria-label="Arquivo de pacote de cenário" />
      </label>
    </div>
    {error && <p role="alert" className="mt-2 text-xs text-red-400">{error}</p>}
    {note && <p role="status" className="mt-2 text-xs text-emerald-400">{note}</p>}
    {imported && <div role="status" className="mt-2 rounded-lg border border-zinc-800 p-2 text-xs" data-testid="scenario-package-report">
      <p className="text-emerald-400">{imported.note}</p>
      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-amber-300">
        {imported.warnings.map((line, index) => <li key={index} className="break-words">{line}</li>)}
      </ul>
      <button type="button" className={`${BTN} mt-2`} onClick={() => navigate(`/scenarios/${imported.id}/edit`)}>
        Abrir o cenário
      </button>
    </div>}
    {rows.length > 0 && <details className="mt-3">
      <summary className="cursor-pointer text-xs text-zinc-400">Lixeira ({rows.length})</summary>
      <p className="mt-1 text-xs text-zinc-500">Cenário apagado fica aqui por {trash.days} dias.</p>
      {bar}
      <ul className="mt-1 space-y-1">
        {rows.map(row => <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-300">
          <span className="min-w-0 break-words">{row.title}</span>
          <span className="flex gap-1">
            <button type="button" className={BTN} disabled={busy} onClick={() => restore(row)}>Restaurar</button>
            <button type="button" className={BTN} disabled={busy} onClick={() => purge(row)}>Apagar de vez</button>
          </span>
        </li>)}
      </ul>
    </details>}
  </div>
}
