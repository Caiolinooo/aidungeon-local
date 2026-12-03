import { useCallback, useEffect, useRef, useState } from 'react'

import { request } from '../api.js'

const RUNNING = ['queued', 'running']
const SOURCE = { local: 'desta máquina', civitai: 'CivitAI', civitai_red: 'CivitAI Red' }

/**
 * A IA escolhe o LoRA de estilo do mundo: procura nos que a máquina já tem
 * e, se nenhum serve, baixa um do CivitAI que caiba na placa.
 * Serve a um cenário (`scenarioId`) ou a uma aventura (`adventureId`).
 */
export default function AutoLora({ adventureId = null, scenarioId = null, onChange, showList = false }) {
  const query = adventureId ? `adventure_id=${adventureId}` : `scenario_id=${scenarioId}`
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const wasRunning = useRef(false)
  const changed = useRef(onChange)
  changed.current = onChange

  const load = useCallback(() => request(`/loras/auto?${query}`)
    .then((next) => {
      setData(next)
      setError('')
      const running = RUNNING.includes(next.state)
      if (wasRunning.current && !running) changed.current?.()
      wasRunning.current = running
      return next
    })
    .catch((err) => setError(err.message)), [query])

  useEffect(() => { load() }, [load])

  const running = RUNNING.includes(data?.state)
  useEffect(() => {
    if (!running) return undefined
    const timer = setInterval(load, 3000)
    return () => clearInterval(timer)
  }, [running, load])

  async function start() {
    setError('')
    try {
      const next = await request('/loras/auto', {
        method: 'POST',
        body: adventureId ? { adventure_id: adventureId } : { scenario_id: scenarioId },
      })
      wasRunning.current = true
      setData((prev) => ({ ...prev, ...next }))
    } catch (err) {
      setError(err.message)
    }
  }

  if (!data) return error ? <p role="alert" className="text-xs text-danger-300">{error}</p> : null
  const picked = data.picked
  return (
    <div className="space-y-2 rounded-xl border border-subtle bg-surface/40 p-3 text-sm" data-testid="auto-lora">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="text-xs font-semibold text-primary">Estilo escolhido pela IA</div>
          <p className="text-[11px] text-muted">
            A IA lê o mundo, procura um LoRA de estilo nos que esta máquina já tem e, se nenhum serve,
            baixa um do CivitAI ou do CivitAI Red que seja do modelo de imagem em uso e caiba na placa.
          </p>
        </div>
        <button
          type="button"
          disabled={running || !data.supported}
          onClick={start}
          className="shrink-0 rounded-lg bg-accent-pri px-3 py-1.5 text-xs font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
        >
          {running ? 'Procurando…' : picked ? 'Escolher de novo' : 'Escolher com a IA'}
        </button>
      </div>
      {!data.supported && (
        <p className="text-[11px] text-muted">
          Só funciona com FLUX.2 Klein, Z-Image-Turbo ou Qwen no ComfyUI desta máquina.
        </p>
      )}
      {showList && data.loras?.length > 0 && (
        <ul className="space-y-1 text-[11px] text-secondary">
          {data.loras.map((row) => (
            <li key={row.name} className="break-all">
              {row.name} · força {row.strength}{row.auto ? ' · escolhido pela IA' : ''}
            </li>
          ))}
        </ul>
      )}
      {running && <p role="status" className="text-xs text-accent-pri">{data.step || 'Procurando…'}</p>}
      {data.state === 'done' && picked && (
        <p className="text-xs text-secondary">
          <span className="font-semibold text-primary">{picked.title}</span>
          {' '}({SOURCE[picked.source] || picked.source}{picked.mb ? `, ${picked.mb} MB` : ''}, força {picked.strength}).
          {data.why ? ` ${data.why}` : ''}
          {picked.page_url && (
            <>
              {' '}
              <a href={picked.page_url} target="_blank" rel="noreferrer" className="text-accent-pri hover:underline">
                Ver a página
              </a>
            </>
          )}
        </p>
      )}
      {['none', 'unsupported'].includes(data.state) && (
        <p className="text-xs text-secondary">Nenhum LoRA aplicado. {data.why}</p>
      )}
      {data.state === 'error' && <p role="alert" className="text-xs text-danger-300">Não deu certo: {data.error}</p>}
      {error && <p role="alert" className="text-xs text-danger-300">{error}</p>}
      {data.automatic && adventureId && data.state === 'idle' && (
        <p className="text-[11px] text-muted">
          A escolha automática está ligada: a IA procura sozinha quando esta aventura pedir a primeira imagem.
        </p>
      )}
    </div>
  )
}
