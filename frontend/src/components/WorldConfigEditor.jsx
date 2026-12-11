import { useEffect, useState } from 'react'
import { getScenarioWorld, putScenarioWorld, validateWorld, worldTemplate } from '../api/world.js'
import WorldEntitiesEditor from './WorldEntitiesEditor.jsx'
import WorldExportV38 from './WorldExportV38.jsx'
import WorldHistory from './WorldHistory.jsx'
import { CONFLICT_TEXT, isSaveConflict } from './worldHistory.js'
import { useToast } from './Toast.jsx'

const BTN = 'rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50'

function parse(text) {
  if (!text.trim()) return { config: {} }
  try {
    const config = JSON.parse(text)
    if (!config || typeof config !== 'object' || Array.isArray(config)) {
      return { error: 'O mundo precisa ser um objeto JSON { ... }.' }
    }
    return { config }
  } catch (e) {
    return { error: `JSON inválido: ${e.message}` }
  }
}

// Editor do JSON de mundo do cenário: regras do motor (desfechos, estágios,
// modos), facções, arcos, eventos, missões e gatilhos. Entra na aventura
// quando ela é criada a partir deste cenário.
export default function WorldConfigEditor({ scenarioId }) {
  const toast = useToast()
  const [text, setText] = useState('')
  const [report, setReport] = useState(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [loaded, setLoaded] = useState(false)
  // ETag do que está gravado: vai no próximo save para não atropelar outra aba.
  const [etag, setEtag] = useState('')
  const [migration, setMigration] = useState([])
  const [conflict, setConflict] = useState(false)
  // JSON que está salvo no servidor, para o editor visual saber o que falta salvar.
  const [saved, setSaved] = useState(null)

  const show = (res) => {
    const config = res?.config || {}
    setText(Object.keys(config).length ? JSON.stringify(config, null, 2) : '')
    setSaved(JSON.stringify(config))
    setEtag(res?.etag || '')
    setMigration(res?.migration || [])
    setConflict(false)
  }

  useEffect(() => {
    // Carrega uma vez: fechar e abrir de novo não apaga o que foi editado.
    if (!scenarioId || !open || loaded) return
    let alive = true
    getScenarioWorld(scenarioId)
      .then((res) => {
        if (!alive) return
        show(res)
        setLoaded(true)
      })
      .catch((e) => toast(e.message))
    return () => { alive = false }
  }, [scenarioId, open, loaded, toast])

  const run = async (fn) => {
    if (busy) return
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      setReport({ ok: false, errors: [e.message], warnings: [] })
    } finally {
      setBusy(false)
    }
  }

  const check = () => run(async () => {
    const parsed = parse(text)
    if (parsed.error) {
      setReport({ ok: false, errors: [parsed.error], warnings: [] })
      return
    }
    setReport(await validateWorld(parsed.config))
  })

  const save = () => run(async () => {
    const parsed = parse(text)
    if (parsed.error) {
      setReport({ ok: false, errors: [parsed.error], warnings: [] })
      return
    }
    let res
    try {
      res = await putScenarioWorld(scenarioId, parsed.config, etag)
    } catch (e) {
      if (!isSaveConflict(e)) throw e
      setConflict(true)
      setReport(null)
      return
    }
    // O servidor devolve o mundo como ficou gravado (ids e formato atual).
    show(res)
    setReport({ ok: true, errors: [], warnings: res?.warnings || [], saved: true })
    toast('Mundo salvo. Vale para aventuras novas deste cenário.')
  })

  const reload = () => run(async () => {
    show(await getScenarioWorld(scenarioId))
    setReport(null)
  })

  const example = () => run(async () => {
    const res = await worldTemplate()
    setText(JSON.stringify(res?.config || {}, null, 2))
    setReport(null)
  })

  const parsed = parse(text)
  return (
    <div className="mt-6 rounded-xl border border-zinc-800 p-4">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between text-left text-sm font-semibold text-zinc-200"
      >
        Editor do mundo
        <span className="text-xs text-zinc-500">{open ? 'fechar' : 'abrir'}</span>
      </button>
      {open && (
        <div className="mt-3 flex flex-col gap-2">
          <p className="text-xs text-zinc-500">
            Desfechos, modos de jogo, facções, arcos com segredos, eventos, missões e gatilhos.
            Entra em cada aventura nova criada deste cenário. Quem joga não vê este JSON; os segredos só chegam ao narrador e ao painel do dono.
          </p>
          {migration.length > 0 && <div className="rounded-lg border border-amber-900 p-2 text-xs text-amber-300">
            {migration.map((line, i) => <p key={i}>{line}</p>)}
            <p>Nada muda até você salvar.</p>
          </div>}
          {conflict && <div role="alert" className="rounded-lg border border-red-900 p-2 text-xs text-red-300">
            <p>{CONFLICT_TEXT}</p>
            <button type="button" onClick={reload} disabled={busy} className={`${BTN} mt-1`}>Recarregar</button>
          </div>}
          {loaded && parsed.config && <WorldEntitiesEditor config={parsed.config} disabled={busy || !loaded}
            scenarioId={scenarioId} saved={saved} etag={etag}
            onConflict={() => { setConflict(true); setReport(null) }}
            onSaved={(config, res) => {
              setSaved(JSON.stringify(config))
              // O salvamento automático muda o que está gravado: o próximo salvar parte dele.
              if (res?.etag) setEtag(res.etag)
              setReport({ ok: true, errors: [], warnings: res?.warnings || [], saved: true })
            }}
            onChange={config => { setText(JSON.stringify(config, null, 2)); setReport(null) }} />}
          <details>
            <summary className="cursor-pointer text-xs text-zinc-400">Configuração completa (JSON)</summary>
          <textarea
            value={text}
            onChange={(e) => { setText(e.target.value); setReport(null) }}
            rows={16}
            spellCheck={false}
            placeholder="{ }"
            className="w-full rounded-lg border border-zinc-700 bg-zinc-900 p-3 font-mono text-xs text-zinc-200 outline-none focus:border-emerald-600"
          />
          </details>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={example} disabled={busy || !loaded} className={BTN}>Carregar exemplo</button>
            <button type="button" onClick={check} disabled={busy || !loaded} className={BTN}>Validar</button>
            <button
              type="button"
              onClick={save}
              disabled={busy || !loaded}
              className="rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-600 disabled:opacity-50"
            >
              Salvar mundo
            </button>
          </div>
          {report && (
            <div className="text-xs">
              {report.ok && <p className="text-emerald-400">{report.saved ? 'Salvo.' : 'Tudo certo.'}</p>}
              {(report.errors || []).map((line, i) => <p key={`e${i}`} className="text-red-400">{line}</p>)}
              {(report.warnings || []).map((line, i) => <p key={`w${i}`} className="text-amber-400">{line}</p>)}
            </div>
          )}
          {loaded && <WorldExportV38 scenarioId={scenarioId} className={BTN} />}
          {loaded && <WorldHistory scenarioId={scenarioId} version={etag}
            onRestored={() => window.location.reload()} />}
        </div>
      )}
    </div>
  )
}
