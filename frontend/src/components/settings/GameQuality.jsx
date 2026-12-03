import { useEffect, useState } from 'react'

import { request } from '../../api.js'
import { useToast } from '../Toast.jsx'

const PRESETS = [
  { id: 'efficient', label: 'Econômico', hint: 'O mais leve: memória padrão, imagem pelo momento, itens sem extras.' },
  { id: 'balanced', label: 'Equilibrado', hint: 'Mais memória, imagem com contexto da cena e nível nos itens.' },
  { id: 'advanced', label: 'Avançado', hint: 'Tudo no máximo, com arte para cada item. Gasta mais da IA e da placa.' },
]

const MEMORY = [
  { id: 'standard', label: 'Padrão', hint: 'Como sempre foi.' },
  { id: 'enhanced', label: 'Reforçada', hint: '75% mais memórias, resumo e cartas no contexto.' },
  { id: 'max', label: 'Máxima', hint: '2,5 vezes mais. A janela de trechos recentes encolhe na mesma medida.' },
]

const RELEVANCE = [
  { id: 'standard', label: 'Padrão', hint: 'A imagem lê os dois últimos trechos.' },
  { id: 'high', label: 'Alta', hint: 'Lê também os trechos anteriores da cena, para acertar objetos e lugar.' },
  { id: 'max', label: 'Máxima', hint: 'Soma mais trechos e o resumo da história.' },
]

const GROUPS = [
  { id: 'story', label: 'Narrador', hint: 'Escreve a história e as sugestões de ação.' },
  { id: 'character', label: 'Personagens', hint: 'Decide como os NPCs reagem e o que fazem entre os turnos.' },
  { id: 'state', label: 'Estado', hint: 'Entende a ação, confere regras e classifica itens. Um modelo pequeno e rápido serve.' },
  { id: 'memory', label: 'Memória', hint: 'Resume o que saiu da janela de contexto.' },
]

const inputCls = 'w-full rounded-lg border border-subtle bg-canvas px-3 py-2 text-xs text-primary placeholder:text-muted focus:border-accent-pri focus:outline-none'

function Choice({ label, options, value, onPick, disabled }) {
  const current = options.find((option) => option.id === value)
  return (
    <div>
      <div className="mb-1.5 text-xs font-semibold text-primary">{label}</div>
      <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label={label}>
        {options.map((option) => (
          <button
            key={option.id}
            type="button"
            role="radio"
            aria-checked={value === option.id}
            disabled={disabled}
            onClick={() => onPick(option.id)}
            className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition disabled:opacity-50 ${value === option.id
              ? 'border-accent-pri bg-accent-pri text-canvas'
              : 'border-subtle bg-elevated text-secondary hover:text-primary'}`}
          >
            {option.label}
          </button>
        ))}
      </div>
      {current && <p className="mt-1 text-[11px] text-secondary">{current.hint}</p>}
    </div>
  )
}

function Toggle({ label, hint, checked, onChange, disabled }) {
  return (
    <label className="flex items-start gap-2.5 text-xs">
      <input
        type="checkbox"
        className="mt-0.5"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>
        <span className="font-semibold text-primary">{label}</span>
        <span className="block text-[11px] text-secondary">{hint}</span>
      </span>
    </label>
  )
}

function RoleModels() {
  const toast = useToast()
  const [data, setData] = useState(null)
  const [form, setForm] = useState({})
  const [busy, setBusy] = useState(false)

  function took(next) {
    setData(next)
    setForm(Object.fromEntries(Object.entries(next.groups).map(([id, group]) => [id, {
      own: group.own, base_url: group.base_url, model_alias: group.model_alias, api_key: '',
    }])))
  }

  useEffect(() => {
    request('/settings/llm/roles').then(took).catch((err) => toast(err.message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (!data) return null
  const set = (id, patch) => setForm((prev) => ({ ...prev, [id]: { ...prev[id], ...patch } }))

  async function save() {
    setBusy(true)
    try {
      const groups = {}
      for (const [id, row] of Object.entries(form)) {
        groups[id] = row.own
          ? { base_url: row.base_url.trim(), model_alias: row.model_alias.trim(), ...(row.api_key ? { api_key: row.api_key } : {}) }
          : { base_url: '', model_alias: '', api_key: '' }
      }
      took(await request('/settings/llm/roles', { method: 'PUT', body: { groups } }))
      toast('Modelos por função salvos.')
    } catch (err) {
      toast(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-3" data-testid="role-models">
      <div className="border-b border-subtle pb-3">
        <h2 className="text-sm font-bold uppercase tracking-wider text-primary">Modelos por função</h2>
        <p className="mt-0.5 text-xs text-secondary">
          Cada função pode usar um modelo diferente do principal ({data.main.model_alias || 'auto'} em {data.main.base_url}).
          Serve qualquer servidor compatível com a API da OpenAI: outro llama.cpp nesta máquina ou uma API externa.
        </p>
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        {GROUPS.map((group) => {
          const row = form[group.id] || {}
          const saved = data.groups[group.id]
          return (
            <div key={group.id} className="space-y-2 rounded-xl border border-subtle bg-surface/50 p-3">
              <div>
                <div className="text-xs font-semibold text-primary">{group.label}</div>
                <p className="text-[11px] text-secondary">{group.hint}</p>
              </div>
              <div className="flex gap-1.5">
                {[[false, 'Modelo principal'], [true, 'Modelo próprio']].map(([own, label]) => (
                  <button
                    key={label}
                    type="button"
                    aria-pressed={Boolean(row.own) === own}
                    onClick={() => set(group.id, { own })}
                    className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium ${Boolean(row.own) === own
                      ? 'border-accent-pri bg-accent-pri text-canvas'
                      : 'border-subtle bg-elevated text-secondary hover:text-primary'}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {row.own && (
                <div className="space-y-1.5">
                  <input
                    className={inputCls}
                    aria-label={`Endereço do servidor de ${group.label}`}
                    placeholder="Endereço (vazio = mesmo servidor do principal)"
                    value={row.base_url}
                    onChange={(event) => set(group.id, { base_url: event.target.value })}
                  />
                  <input
                    className={inputCls}
                    aria-label={`Modelo de ${group.label}`}
                    placeholder="Nome do modelo (vazio = o primeiro do servidor)"
                    value={row.model_alias}
                    onChange={(event) => set(group.id, { model_alias: event.target.value })}
                  />
                  <input
                    className={inputCls}
                    type="password"
                    autoComplete="off"
                    aria-label={`Chave da API de ${group.label}`}
                    placeholder={saved.api_key ? `Chave salva (${saved.api_key})` : 'Chave da API (se o servidor pedir)'}
                    value={row.api_key}
                    onChange={(event) => set(group.id, { api_key: event.target.value })}
                  />
                </div>
              )}
            </div>
          )
        })}
      </div>
      <button
        type="button"
        disabled={busy}
        onClick={save}
        className="rounded-xl bg-accent-pri px-4 py-1.5 text-xs font-semibold text-canvas shadow hover:bg-accent-hov disabled:opacity-50"
      >
        {busy ? 'Salvando…' : 'Salvar modelos'}
      </button>
    </section>
  )
}

export default function GameQuality() {
  const toast = useToast()
  const [game, setGame] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    request('/settings/game').then(setGame).catch((err) => toast(err.message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function change(body) {
    setBusy(true)
    try {
      setGame(await request('/settings/game', { method: 'PUT', body }))
    } catch (err) {
      toast(err.message)
    } finally {
      setBusy(false)
    }
  }

  if (!game) return <p className="text-xs text-secondary">Carregando…</p>
  const preset = PRESETS.find((row) => row.id === game.preset)
  return (
    <div className="space-y-8" data-testid="game-quality">
      <section className="space-y-4">
        <div className="border-b border-subtle pb-3">
          <h2 className="text-sm font-bold uppercase tracking-wider text-primary">Qualidade do jogo</h2>
          <p className="mt-0.5 text-xs text-secondary">
            Um preset ajusta tudo de uma vez; mexer num item abaixo vira "Personalizado". Cada mudança é salva na hora.
          </p>
        </div>
        <div>
          <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Preset">
            {PRESETS.map((row) => (
              <button
                key={row.id}
                type="button"
                role="radio"
                aria-checked={game.preset === row.id}
                disabled={busy}
                onClick={() => change({ preset: row.id })}
                className={`rounded-xl border px-4 py-2 text-xs font-semibold transition disabled:opacity-50 ${game.preset === row.id
                  ? 'border-accent-pri bg-accent-pri text-canvas'
                  : 'border-subtle bg-elevated text-secondary hover:text-primary'}`}
              >
                {row.label}
              </button>
            ))}
            {game.preset === 'custom' && (
              <span className="rounded-xl border border-accent-pri px-4 py-2 text-xs font-semibold text-accent-pri">
                Personalizado
              </span>
            )}
          </div>
          <p className="mt-1 text-[11px] text-secondary">
            {preset ? preset.hint : 'Combinação escolhida por você.'}
          </p>
        </div>
        <Choice
          label="Profundidade da memória"
          options={MEMORY}
          value={game.memory_depth}
          disabled={busy}
          onPick={(value) => change({ memory_depth: value })}
        />
        <Choice
          label="Relevância da imagem"
          options={RELEVANCE}
          value={game.image_relevance}
          disabled={busy}
          onPick={(value) => change({ image_relevance: value })}
        />
        <div className="space-y-2">
          <div className="text-xs font-semibold text-primary">Itens</div>
          <Toggle
            label="Gerar o nível dos itens"
            hint="Itens achados no caminho ganham um nível (comum, incomum, raro, épico, lendário), dado pela função de Estado."
            checked={game.item_tiers}
            disabled={busy}
            onChange={(value) => change({ item_tiers: value })}
          />
          <Toggle
            label="Arte dos itens"
            hint="Pinta um ícone para cada item do inventário. Entra na fila de imagens, atrás da cena e dos retratos."
            checked={game.item_artwork}
            disabled={busy}
            onChange={(value) => change({ item_artwork: value })}
          />
        </div>
      </section>
      <RoleModels />
    </div>
  )
}
