import { useCallback, useEffect, useState } from 'react'
import { downloadJson, getRevision, listRevisions, restoreRevision, revisionDiff } from '../api/scenarioDrafts.js'
import { useConfirm } from '../confirm.jsx'
import { diffLines, revisionLabel } from './worldHistory.js'

const BTN = 'rounded-lg border border-zinc-700 px-2 py-1 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50'

// Histórico do cenário: cada gravação com conteúdo novo é uma revisão que não
// muda mais. Restaurar cria uma revisão nova no topo; nada é apagado.
export default function WorldHistory({ scenarioId, version, onRestored }) {
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState(null)
  const [keep, setKeep] = useState(50)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [detail, setDetail] = useState(null)
  const { ask, bar } = useConfirm()

  const load = useCallback(async () => {
    try {
      const res = await listRevisions(scenarioId)
      setRows(res.revisions || [])
      setKeep(res.keep || 50)
      setError('')
    } catch (err) { setError(err.message) }
  }, [scenarioId])

  // `version` muda a cada gravação do mundo: a lista acompanha.
  useEffect(() => { if (open) load() }, [open, version, load])

  const run = async (fn) => {
    if (busy) return
    setBusy(true); setError('')
    try { await fn() } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  const showDiff = (rev) => run(async () => {
    setDetail({ id: rev.id, lines: diffLines(await revisionDiff(scenarioId, rev.id)) })
  })
  const download = (rev) => run(async () => {
    const full = await getRevision(scenarioId, rev.id)
    downloadJson(`revisao-${rev.seq}.json`, full.snapshot)
  })
  const restore = (rev) => {
    if (!ask('restore-' + rev.id, `Voltar para a revisão #${rev.seq}? A versão de agora continua no histórico.`)) return
    run(async () => {
      await restoreRevision(scenarioId, rev.id)
      onRestored?.()
    })
  }

  return <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)} data-testid="world-history">
    <summary className="cursor-pointer text-xs text-zinc-400">Histórico</summary>
    <div className="mt-2 space-y-2">
      <p className="text-xs text-zinc-500">
        Cada gravação com mudança vira uma revisão. Ficam as {keep} mais recentes.
      </p>
      {bar}
      {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
      {rows && rows.length === 0 && <p className="text-xs text-zinc-500">Nenhuma revisão ainda.</p>}
      <ul className="space-y-2">
        {(rows || []).map((rev, index) => <li key={rev.id} className="rounded-lg border border-zinc-800 p-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-zinc-300">{revisionLabel(rev)}{index === 0 && ' · atual'}</span>
            <span className="flex flex-wrap gap-1">
              <button type="button" className={BTN} disabled={busy} onClick={() => showDiff(rev)}>O que mudou</button>
              <button type="button" className={BTN} disabled={busy} onClick={() => download(rev)}>Baixar</button>
              {index > 0 && <button type="button" className={BTN} disabled={busy} onClick={() => restore(rev)}>Restaurar</button>}
            </span>
          </div>
          {detail?.id === rev.id && <ul className="mt-1 text-xs text-zinc-400">
            {detail.lines.map((line, i) => <li key={i} className="break-words">{line}</li>)}
          </ul>}
        </li>)}
      </ul>
    </div>
  </details>
}
