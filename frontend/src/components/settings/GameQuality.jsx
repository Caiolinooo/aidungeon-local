import { useEffect, useState } from 'react'

import { request } from '../../api.js'
import { useToast } from '../Toast.jsx'
import ProviderModelPicker from './ProviderModelPicker.jsx'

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
  { id: 'vision', label: 'Aparência e fichas', hint: 'Lê as fotos e os retratos dos personagens e completa as fichas. Precisa de um modelo que enxergue imagens. Num servidor de nuvem, lê até três personagens ao mesmo tempo.' },
  { id: 'image_prompt', label: 'Prompts de imagem', hint: 'Monta e traduz o texto que vai para o gerador de imagens. Um modelo pequeno e rápido serve, e deixa cada imagem começar mais cedo.' },
  // Papel `life`: sem modelo próprio, usa o da crônica (grupo Personagens).
  { id: 'world', label: 'Vida do mundo', fallback: 'Modelo de Personagens', hint: 'Monta o perfil de cada personagem (traços, desejos, casa, trabalho e natureza) e escreve a crônica do dia. Roda em segundo plano, nunca no meio do turno. Sem modelo próprio, usa o de Personagens.' },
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

const SAME_SERVER = 'main'
const OTHER_SERVER = 'custom'

function rowFromSaved(group) {
  const source = group.profile_id
    ? `profile:${group.profile_id}`
    : group.base_url ? OTHER_SERVER : SAME_SERVER
  return {
    own: group.own, source, base_url: group.base_url, model_alias: group.model_alias, api_key: '',
  }
}

function JevSwitch({ jev, busy, onChange }) {
  const state = !jev.installed
    ? ['Não instalado nesta máquina', 'border-subtle text-muted']
    : jev.ready
      ? ['Instalado e respondendo', 'border-accent-800 text-accent-pri']
      : ['Instalado, mas não respondeu agora', 'border-warn-800 text-warn-300']
  return (
    <div className="space-y-1.5 border-t border-subtle pt-2.5" data-testid="jev-switch">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold text-primary">Jev, o juiz de reações</span>
        <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${state[1]}`}>{state[0]}</span>
      </div>
      <Toggle
        label="Usar o Jev nas reações dos NPCs"
        hint={`${jev.model} roda na CPU desta máquina e escolhe a reação do NPC (aceita, aceita em parte, recusa ou age por conta própria) em menos de um segundo. O modelo de Personagens escreve o resto. Sem certeza, ou com mais de três NPCs na cena, quem decide é o modelo de Personagens.`}
        checked={jev.enabled}
        disabled={busy || !jev.installed}
        onChange={onChange}
      />
    </div>
  )
}

function RoleModels() {
  const toast = useToast()
  const [data, setData] = useState(null)
  const [profiles, setProfiles] = useState([])
  const [form, setForm] = useState({})
  const [busy, setBusy] = useState(false)

  function took(next) {
    setData(next)
    setForm(Object.fromEntries(Object.entries(next.groups).map(([id, group]) => [id, rowFromSaved(group)])))
  }

  useEffect(() => {
    request('/settings/llm/roles').then(took).catch((err) => toast(err.message))
    request('/settings/profiles')
      .then((res) => setProfiles((res.profiles || []).filter((prof) => (prof.capabilities || []).includes('llm'))))
      .catch(() => setProfiles([]))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (!data) return null
  const set = (id, patch) => setForm((prev) => ({ ...prev, [id]: { ...prev[id], ...patch } }))

  // `keepForm`: o interruptor do Jev salva na hora e não desfaz o que está sendo editado.
  async function send(body, done, keepForm = false) {
    setBusy(true)
    try {
      const next = await request('/settings/llm/roles', { method: 'PUT', body })
      if (keepForm) setData(next)
      else took(next)
      toast(done, 'ok')
    } catch (err) {
      toast(err.message)
    } finally {
      setBusy(false)
    }
  }

  function save() {
    const groups = {}
    for (const [id, row] of Object.entries(form)) {
      const model_alias = row.model_alias.trim()
      if (!row.own) {
        groups[id] = { profile_id: '', base_url: '', model_alias: '', api_key: '' }
      } else if (row.source.startsWith('profile:')) {
        groups[id] = { profile_id: row.source.slice(8), model_alias }
      } else if (row.source === OTHER_SERVER) {
        groups[id] = {
          profile_id: '', base_url: row.base_url.trim(), model_alias,
          ...(row.api_key ? { api_key: row.api_key } : {}),
        }
      } else {
        groups[id] = { profile_id: '', base_url: '', model_alias, api_key: '' }
      }
    }
    const empty = Object.entries(form).find(([id, row]) => row.own
      && !groups[id].profile_id && !groups[id].base_url && !groups[id].model_alias)
    if (empty) {
      const group = GROUPS.find((item) => item.id === empty[0])
      toast(`Escolha o modelo de ${group?.label}, ou volte para ${group?.fallback ? 'o modelo de Personagens' : 'o modelo principal'}.`)
      return
    }
    send({ groups }, 'Modelos por função salvos.')
  }

  return (
    <section className="space-y-3" data-testid="role-models">
      <div className="border-b border-subtle pb-3">
        <h2 className="text-sm font-bold uppercase tracking-wider text-primary">Modelos por função</h2>
        <p className="mt-0.5 text-xs text-secondary">
          Cada função pode usar um modelo diferente do principal ({data.main.model_alias || 'auto'} em {data.main.base_url}).
          Escolha um perfil salvo em Perfis e APIs, o próprio servidor principal com outro modelo, ou outro endereço compatível com a API da OpenAI.
        </p>
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        {/* Só as funções que o servidor conhece (um backend antigo não tem "world"). */}
        {GROUPS.filter((group) => data.groups[group.id]).map((group) => {
          const row = form[group.id] || {}
          const saved = data.groups[group.id]
          const profile = row.source?.startsWith('profile:')
            ? profiles.find((prof) => prof.id === row.source.slice(8))
            : null
          return (
            <div key={group.id} className="space-y-2.5 rounded-xl border border-subtle bg-surface/50 p-3">
              <div>
                <div className="text-xs font-semibold text-primary">{group.label}</div>
                <p className="text-[11px] text-secondary">{group.hint}</p>
                {saved.own && (
                  <p className="mt-1 break-all font-mono text-[11px] text-accent-pri">
                    Em uso: {saved.effective.model_alias || 'auto'} · {saved.effective.base_url}
                  </p>
                )}
              </div>
              <div className="flex gap-1.5">
                {[[false, group.fallback || 'Modelo principal'], [true, 'Modelo próprio']].map(([own, label]) => (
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
                <div className="space-y-2">
                  <label className="block text-[11px] font-semibold text-secondary">
                    Servidor
                    <select
                      className={`${inputCls} mt-1`}
                      value={row.source}
                      onChange={(event) => set(group.id, { source: event.target.value, model_alias: '' })}
                    >
                      <option value={SAME_SERVER}>O mesmo do modelo principal</option>
                      {profiles.map((prof) => (
                        <option key={prof.id} value={`profile:${prof.id}`}>Perfil: {prof.name}</option>
                      ))}
                      {row.source?.startsWith('profile:') && !profile && (
                        <option value={row.source}>Perfil apagado</option>
                      )}
                      <option value={OTHER_SERVER}>Outro endereço…</option>
                    </select>
                  </label>
                  {row.source === OTHER_SERVER && (
                    <>
                      <input
                        className={inputCls}
                        aria-label={`Endereço do servidor de ${group.label}`}
                        placeholder="https://servidor/v1"
                        value={row.base_url}
                        onChange={(event) => set(group.id, { base_url: event.target.value })}
                      />
                      <input
                        className={inputCls}
                        type="password"
                        autoComplete="new-password"
                        aria-label={`Chave da API de ${group.label}`}
                        placeholder={saved.api_key ? `Chave salva (${saved.api_key})` : 'Chave da API (se o servidor pedir)'}
                        value={row.api_key}
                        onChange={(event) => set(group.id, { api_key: event.target.value })}
                      />
                    </>
                  )}
                  <label className="block text-[11px] font-semibold text-secondary">
                    Modelo
                    <input
                      className={`${inputCls} mt-1 font-mono`}
                      aria-label={`Modelo de ${group.label}`}
                      placeholder={profile?.llm?.model_alias
                        ? `${profile.llm.model_alias} (o do perfil)`
                        : 'Escolha na lista abaixo ou digite o nome'}
                      value={row.model_alias}
                      onChange={(event) => set(group.id, { model_alias: event.target.value })}
                    />
                  </label>
                  <ProviderModelPicker
                    kind="llm"
                    profileId={profile?.id || null}
                    baseUrl={row.source === OTHER_SERVER ? row.base_url : (profile ? '' : data.main.base_url)}
                    apiKey={row.source === OTHER_SERVER ? row.api_key : ''}
                    selectedModel={row.model_alias}
                    onSelectModel={(model) => set(group.id, { model_alias: model })}
                    title={`Modelos para ${group.label}`}
                    subtitle="Puxe a lista do servidor escolhido, pesquise e clique em Usar. Vale depois de Salvar modelos."
                  />
                </div>
              )}
              {group.id === 'character' && (
                <JevSwitch
                  jev={data.jev}
                  busy={busy}
                  onChange={(enabled) => send({ groups: {}, jev: enabled },
                    enabled ? 'Jev ligado.' : 'Jev desligado.', true)}
                />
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
        <div className="space-y-2">
          <div className="text-xs font-semibold text-primary">Estilo das imagens</div>
          <Toggle
            label="A IA escolhe o LoRA de cada mundo"
            hint="Na primeira imagem de uma aventura sem LoRA, a IA procura um estilo que combine com o mundo: primeiro nos LoRAs que esta máquina já tem; se nenhum serve, baixa um do CivitAI ou do CivitAI Red, do mesmo modelo de imagem em uso e dentro do que a placa aguenta. Fora dos presets. O botão para escolher na hora fica no editor do mundo e nas Configurações da aventura."
            checked={Boolean(game.auto_lora)}
            disabled={busy}
            onChange={(value) => change({ auto_lora: value })}
          />
        </div>
      </section>
      <RoleModels />
    </div>
  )
}
