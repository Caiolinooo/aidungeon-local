import { useEffect, useState } from 'react'

import { request } from '../api.js'
import AutoLora from './AutoLora.jsx'

const MAX = 4
const inputCls = 'rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-sm text-zinc-100'

/** LoRAs de estilo do mundo: toda imagem das aventuras dele sai com eles. */
export default function ScenarioLoras({ scenarioId, onChange }) {
  const [rows, setRows] = useState(null)
  const [installed, setInstalled] = useState({ loras: [], known: false })
  const [name, setName] = useState('')
  const [strength, setStrength] = useState('0.8')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function reload() {
    request(`/scenarios/${scenarioId}/world`)
      .then((data) => setRows(Array.isArray(data.config?.image_loras) ? data.config.image_loras : []))
      .catch((err) => setError(err.message))
    request('/settings/image/loras').then(setInstalled).catch(() => {})
  }

  useEffect(() => {
    reload()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scenarioId])

  async function save(next) {
    setBusy(true)
    setError('')
    try {
      // Lê o mundo de novo antes de gravar: o editor de JSON abaixo pode ter salvado outra coisa.
      const current = await request(`/scenarios/${scenarioId}/world`)
      const config = { ...(current.config || {}) }
      if (next.length) config.image_loras = next
      else delete config.image_loras
      const saved = await request(`/scenarios/${scenarioId}/world`, { method: 'PUT', body: { config } })
      setRows(saved.config?.image_loras || [])
      onChange?.()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  function add(event) {
    event.preventDefault()
    const file = name.trim()
    const value = Number(strength)
    if (!file || !(value > 0 && value <= 2)) {
      setError('Informe o arquivo do LoRA e uma força entre 0 e 2.')
      return
    }
    setName('')
    save([...(rows || []).filter((row) => row.name !== file), { name: file, strength: value }])
  }

  const missing = (file) => installed.known && !installed.loras.includes(file)
  return (
    <section className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="scenario-loras">
      <h2 className="text-sm font-semibold">Estilo das imagens (LoRA){rows ? ` (${rows.length})` : ''}</h2>
      <p className="mt-1 text-xs text-zinc-500">
        Todas as imagens das aventuras deste mundo usam estes LoRAs, além dos do modelo de imagem.
        O arquivo precisa estar na pasta de LoRAs do ComfyUI; um arquivo que a máquina não tem é ignorado.
      </p>
      {error && <p role="alert" className="mt-2 text-sm text-red-400">{error}</p>}
      <div className="mt-3">
        <AutoLora scenarioId={scenarioId} onChange={() => { reload(); onChange?.() }} />
      </div>
      <ul className="mt-2 flex flex-col gap-2">
        {(rows || []).map((row) => (
          <li key={row.name} className="flex items-center justify-between gap-3 rounded-lg border border-zinc-800 p-3 text-sm">
            <span className="min-w-0">
              <span className="block break-all font-medium">{row.name}</span>
              <span className="block text-xs text-zinc-500">
                força {row.strength}{row.auto ? ' · escolhido pela IA' : ''}
                {row.trigger ? ` · palavras do estilo: ${row.trigger}` : ''}
                {missing(row.name) ? ' · não está instalado no ComfyUI em uso' : ''}
              </span>
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={() => save(rows.filter((item) => item.name !== row.name))}
              className="shrink-0 text-xs text-red-400 hover:underline disabled:opacity-50"
            >
              Remover
            </button>
          </li>
        ))}
      </ul>
      {rows && rows.length < MAX && (
        <form onSubmit={add} className="mt-3 flex flex-wrap items-center gap-2">
          <input
            list="installed-loras"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="arquivo.safetensors"
            aria-label="Arquivo do LoRA"
            className={`${inputCls} min-w-0 flex-1`}
          />
          <datalist id="installed-loras">
            {installed.loras.map((file) => <option key={file} value={file} />)}
          </datalist>
          <input
            type="number"
            min="0.05"
            max="2"
            step="0.05"
            value={strength}
            onChange={(event) => setStrength(event.target.value)}
            aria-label="Força do LoRA"
            className={`${inputCls} w-24`}
          />
          <button
            disabled={busy || !name.trim()}
            className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            Adicionar
          </button>
        </form>
      )}
    </section>
  )
}
