import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { api, request } from '../api.js'
import { createPlaytest, discardPlaytest, listPlaytests, runPlaytest } from '../api/studio.js'
import { reportView, runState, scriptLines } from './playtestReport.js'

const inputCls = 'rounded border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-sm text-zinc-100'

function Report({ run }) {
  const state = runState(run)
  if (state === 'idle') return null
  if (state === 'running') return <p className="mt-2 text-xs text-amber-300">Teste automático rodando…</p>
  if (state === 'failed') {
    return <p role="alert" className="mt-2 text-xs text-red-400">O teste automático parou: {run.error || 'erro desconhecido'}</p>
  }
  const view = reportView(run.report)
  const row = (item) => (
    <li key={item.id} className={item.hit ? 'text-emerald-300' : 'text-zinc-400'}>
      {item.hit ? '✓' : '—'} {item.text}
    </li>
  )
  return (
    <div className="mt-2 rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-xs" data-testid="playtest-report">
      <p className={view.tone === 'danger' ? 'font-medium text-red-400' : 'font-medium text-zinc-200'}>{view.headline}</p>
      {view.errors.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1 text-red-400">
          {view.errors.map((text) => <li key={text} className="break-words">{text}</li>)}
        </ul>
      )}
      {view.triggers.length > 0 && (
        <>
          <p className="mt-2 text-zinc-500">Gatilhos</p>
          <ul className="mt-1 flex flex-col gap-1 break-words">{view.triggers.map(row)}</ul>
        </>
      )}
      {view.quests.length > 0 && (
        <>
          <p className="mt-2 text-zinc-500">Missões</p>
          <ul className="mt-1 flex flex-col gap-1 break-words">{view.quests.map(row)}</ul>
        </>
      )}
      {view.triggers.length === 0 && view.quests.length === 0 && (
        <p className="mt-2 text-zinc-500">Este mundo não tem gatilhos nem missões para conferir.</p>
      )}
    </div>
  )
}

/** Partidas de teste do rascunho: jogar, deixar o testador jogar, descartar. */
export default function PlaytestPanel({ scenarioId }) {
  const [tests, setTests] = useState(null)
  const [saves, setSaves] = useState([])
  const [quests, setQuests] = useState([])
  const [from, setFrom] = useState('')
  const [level, setLevel] = useState('')
  const [quest, setQuest] = useState('')
  const [turns, setTurns] = useState(4)
  const [script, setScript] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(
    () => listPlaytests(scenarioId).then((data) => setTests(data.playtests || [])).catch((err) => setError(err.message)),
    [scenarioId],
  )
  useEffect(() => { load() }, [load])
  useEffect(() => {
    api.listAdventures()
      .then((rows) => setSaves((rows || []).filter((row) => row.source !== 'playtest' && !row.shared_by)))
      .catch(() => setSaves([]))
    request(`/scenarios/${scenarioId}/world`)
      .then((data) => setQuests(((data.config || {}).quests || []).filter((row) => row && row.id && row.title)))
      .catch(() => setQuests([]))
  }, [scenarioId])

  // Enquanto um teste automático roda, a lista se atualiza sozinha.
  const running = (tests || []).some((item) => runState(item.run) === 'running')
  useEffect(() => {
    if (!running) return undefined
    const timer = setInterval(load, 3000)
    return () => clearInterval(timer)
  }, [running, load])

  async function act(operation) {
    setBusy(true)
    setError('')
    try {
      await operation()
      await load()
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  const create = () => act(() => createPlaytest(scenarioId, {
    from_adventure_id: from || null,
    level: level ? Number(level) : null,
    quest_id: quest || null,
  }))
  const auto = (id) => act(() => runPlaytest(scenarioId, id, { turns: Number(turns) || 4, script: scriptLines(script) }))

  return (
    <section className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="playtest-panel">
      <h2 className="text-sm font-semibold">Testar sem mexer na campanha</h2>
      <p className="mt-1 text-xs text-zinc-500">
        A partida de teste é uma cópia: nada do que acontece nela chega aos seus saves. Salve o rascunho antes de testar.
      </p>
      {error && <p role="alert" className="mt-2 text-sm text-red-400">{error}</p>}

      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="flex min-w-0 flex-col gap-1 text-xs text-zinc-400">
          Começar de
          <select className={`${inputCls} max-w-[16rem]`} value={from} onChange={(event) => setFrom(event.target.value)}>
            <option value="">Rascunho (do início)</option>
            {saves.map((save) => <option key={save.id} value={save.id}>Cópia de: {save.title}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-zinc-400">
          Nível
          <input
            className={`${inputCls} w-20`} type="number" min="1" max="100" placeholder="—"
            value={level} onChange={(event) => setLevel(event.target.value)}
          />
        </label>
        {quests.length > 0 && (
          <label className="flex min-w-0 flex-col gap-1 text-xs text-zinc-400">
            Missão já aceita
            <select className={`${inputCls} max-w-[16rem]`} value={quest} onChange={(event) => setQuest(event.target.value)}>
              <option value="">Nenhuma</option>
              {quests.map((row) => <option key={row.id} value={row.id}>{row.title}</option>)}
            </select>
          </label>
        )}
        <button
          type="button" disabled={busy} onClick={create}
          className="rounded bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          Criar partida de teste
        </button>
      </div>

      {tests && tests.length > 0 && (
        <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-zinc-800 pt-3">
          <label className="flex flex-col gap-1 text-xs text-zinc-400">
            Turnos do teste automático
            <input
              className={`${inputCls} w-20`} type="number" min="1" max="12"
              value={turns} onChange={(event) => setTurns(event.target.value)}
            />
          </label>
          <label className="flex min-w-0 flex-1 basis-64 flex-col gap-1 text-xs text-zinc-400">
            Roteiro (opcional, uma ação por linha; o resto a IA escolhe)
            <textarea
              className={`${inputCls} min-h-[2.25rem] w-full`} rows={2}
              value={script} onChange={(event) => setScript(event.target.value)}
            />
          </label>
        </div>
      )}

      <ul className="mt-3 flex flex-col gap-2">
        {(tests || []).map((item) => (
          <li key={item.id} className="rounded-lg border border-zinc-800 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="min-w-0 text-sm">
                <span className="mr-2 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-300">Teste</span>
                <span className="break-words">{item.title}</span>
                <span className="ml-2 text-xs text-zinc-500">{item.action_count} {item.action_count === 1 ? 'entrada' : 'entradas'}</span>
              </span>
              <span className="flex flex-wrap items-center gap-2 text-sm">
                <Link to={`/play/${item.id}`} className="text-emerald-400 hover:underline">Jogar</Link>
                <button
                  type="button" disabled={busy || runState(item.run) === 'running'} onClick={() => auto(item.id)}
                  className="rounded border border-zinc-700 px-2 py-1 text-xs hover:bg-zinc-800 disabled:opacity-50"
                >
                  Testar sozinho
                </button>
                <button
                  type="button" disabled={busy} onClick={() => act(() => discardPlaytest(scenarioId, item.id))}
                  className="rounded border border-red-900 px-2 py-1 text-xs text-red-400 hover:bg-red-950 disabled:opacity-50"
                >
                  Descartar
                </button>
              </span>
            </div>
            <Report run={item.run} />
          </li>
        ))}
      </ul>
      {tests && tests.length === 0 && <p className="mt-2 text-sm text-zinc-500">Nenhuma partida de teste.</p>}
    </section>
  )
}
