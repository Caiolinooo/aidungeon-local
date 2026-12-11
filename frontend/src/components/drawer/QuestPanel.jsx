import { useState } from 'react'
import { addGoal, createQuest, deleteGoal, deleteQuest, finishGoal, transitionQuest } from '../../api/quests.js'
import SearchBox from './SearchBox.jsx'
import { needsSearch } from './listSearch.js'
import { questGroups, requiresText, rewardText } from './questView.js'

const STATUS_LABEL = {
  hidden: 'Oculta',
  planned: 'Planejada',
  available: 'Disponível',
  accepted: 'Aceita',
  completed: 'Concluída',
  failed: 'Falhou',
}

const NEXT = {
  hidden: [
    { status: 'planned', label: 'Planejar' },
    { status: 'available', label: 'Disponibilizar' },
  ],
  planned: [
    { status: 'available', label: 'Disponibilizar' },
  ],
  available: [
    { status: 'accepted', label: 'Aceitar' },
  ],
  accepted: [
    { status: 'completed', label: 'Concluir' },
    { status: 'failed', label: 'Falhar' },
  ],
  failed: [
    { status: 'planned', label: 'Replanejar' },
  ],
  completed: [],
}

const FACTS = [
  { id: 'hp', label: 'PV', numeric: true, op: 'lte' },
  { id: 'gold', label: 'Ouro', numeric: true, op: 'gte' },
  { id: 'san', label: 'SAN', numeric: true, op: 'lte' },
  { id: 'item', label: 'Item', numeric: false },
  { id: 'location', label: 'Local', numeric: false },
  { id: 'relation', label: 'Relação', numeric: true, op: 'gte' },
]

const OPS = [
  { id: 'lte', label: '≤' },
  { id: 'lt', label: '<' },
  { id: 'eq', label: '=' },
  { id: 'gte', label: '≥' },
  { id: 'gt', label: '>' },
  { id: 'ne', label: '≠' },
]

const REL_STATS = ['trust', 'fear', 'affinity', 'relationship', 'distrust', 'desire', 'boldness']

function Bar({ value, max }) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0
  return (
    <div className="h-2 overflow-hidden rounded-full bg-elevated">
      <div className="h-full bg-accent-pri" style={{ width: `${pct}%` }} />
    </div>
  )
}

const EFFECT_LABEL = {
  story: (row) => `narra: ${row.text}`,
  flag: (row) => `flag ${row.name}=${row.value}`,
  event_start: (row) => `começa evento ${row.event_id}`,
  quest_add: (row) => `nova missão ${row.title}`,
  arc_reveal: (row) => `revela segredo de ${row.arc_id}`,
  arc_status: (row) => `arco ${row.arc_id} ${{ active: 'ativo', concluded: 'concluído', failed: 'fracassado' }[row.status] || row.status}`,
  faction: (row) => `facção ${row.faction_id} ${row.delta > 0 ? '+' : ''}${row.delta}`,
  xp: (row) => `+${row.amount} XP`,
  item: (row) => (row.qty > 0 ? `ganha ${row.name}` : `perde ${row.name}`),
  resource: (row) => `${row.name} ${row.delta > 0 ? '+' : ''}${row.delta}`,
  party_add: (row) => `${row.name || row.card_id} entra no grupo`,
  party_remove: (row) => `${row.name || row.card_id} sai do grupo`,
  end_game: (row) => `fim de jogo (${{ win: 'vitória', lose: 'derrota', end: 'fim' }[row.result] || row.result})`,
  realm_reveal: (row) => `revela o reino ${row.name}`,
  attribute: (row) => `atributo ${row.name} ${row.delta > 0 ? '+' : ''}${row.delta}`,
  skill: (row) => `perícia ${row.name} ${row.delta > 0 ? '+' : ''}${row.delta}`,
  location_move: (row) => `leva o grupo para ${row.title || row.card_id}`,
}

function effectLabel(row) {
  const fn = EFFECT_LABEL[row?.type]
  if (fn) return fn(row)
  return STATUS_LABEL[row.status] || row.status || (row.progress_delta ? `+${row.progress_delta}` : 'progresso')
}

function triggerLine(trigger) {
  const when = (trigger.when || []).map((clause) => {
    if (clause.fact === 'item') return `item ${clause.name}`
    if (clause.fact === 'location') return `local ${clause.title || clause.place || clause.location_id || ''}`
    if (clause.fact === 'relation') {
      const who = clause.card_id || `${clause.a || ''}–${clause.b || ''}`
      return `relação ${who} ${clause.stat || ''} ${clause.op || 'gte'} ${clause.value}`
    }
    if (clause.fact === 'npc_state') return `${clause.name || clause.card_id} ${clause.op === 'ne' ? 'não está' : 'está'} ${clause.value}`
    if (clause.fact === 'foe_type') return `inimigo ${clause.value} ${clause.state === 'defeated' ? 'derrotado' : 'em luta'}`
    if (clause.fact === 'in_combat') return clause.value === false ? 'fora de combate' : 'em combate'
    if (clause.fact === 'skill' || clause.fact === 'attribute') {
      return `${clause.fact === 'skill' ? 'perícia' : 'atributo'} ${clause.name} ${clause.op || 'gte'} ${clause.value}`
    }
    return `${clause.fact} ${clause.op || ''} ${clause.value ?? ''}`
  }).join(' e ')
  const effect = (trigger.apply || []).map(effectLabel).join(', ')
  const done = trigger.recurring ? ' · repete' : (trigger.applied ? ' · aplicado' : '')
  return `${when} → ${effect}${done}`
}

// Uma missão do diário. Só o dono da aventura muda status, estágios e apaga.
function QuestCard({ adventureId, quest, rules, owner, busy, onRun }) {
  const progress = quest.progress || { value: 0, target: 1 }
  const ownTriggers = rules.filter((trigger) => (trigger.apply || []).some((effect) => effect.quest_id === quest.id))
  const actions = (NEXT[quest.status] || []).filter(action => !quest.delivery || !['accepted', 'completed'].includes(action.status))
  const locked = quest.status === 'completed' || quest.status === 'failed'
  const reward = rewardText(quest)
  const requires = requiresText(quest)
  return (
    <li className="flex flex-col gap-1 rounded-lg bg-elevated p-2">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="font-semibold">{quest.title}</div>
          <div className="text-[11px] text-muted">{STATUS_LABEL[quest.status] || quest.status}</div>
        </div>
        {owner && (
          <button
            type="button"
            disabled={busy}
            onClick={() => onRun(() => deleteQuest(adventureId, quest.id))}
            className="text-[11px] text-danger-300 hover:underline disabled:opacity-40"
          >
            apagar
          </button>
        )}
      </div>
      {quest.description && <p className="text-[11px] text-secondary">{quest.description}</p>}
      {requires && <p className="text-[11px] text-muted">{requires}</p>}
      {reward && (
        <p className="text-[11px] text-accent-pri">
          <span className="text-muted">Recompensa: </span>{reward}
        </p>
      )}
      <div className="text-[11px] text-muted">Progresso {progress.value}/{progress.target}</div>
      <Bar value={progress.value || 0} max={progress.target || 1} />
      {(quest.stages || []).length > 0 && (
        <ul className="flex flex-col gap-1">
          {quest.stages.map((stage) => (
            <li key={stage.id} className="flex items-center gap-2 text-[11px]">
              <input
                type="checkbox"
                checked={!!stage.done}
                disabled={busy || locked || !owner}
                onChange={(e) => onRun(() => transitionQuest(adventureId, quest.id, {
                  stage_id: stage.id,
                  done: e.target.checked,
                }))}
              />
              <span className={stage.done ? 'text-muted line-through' : ''}>{stage.title}</span>
            </li>
          ))}
        </ul>
      )}
      {ownTriggers.map((trigger) => (
        <p key={trigger.id} className="text-[11px] text-info">{triggerLine(trigger)}</p>
      ))}
      {owner && actions.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {actions.map((action) => (
            <button
              key={action.status}
              type="button"
              disabled={busy}
              onClick={() => onRun(() => transitionQuest(adventureId, quest.id, { status: action.status }))}
              className="rounded-lg bg-accent-pri px-2 py-0.5 text-[11px] font-semibold text-canvas disabled:opacity-40"
            >
              {action.label}
            </button>
          ))}
        </div>
      )}
    </li>
  )
}

function Group({ title, rows, ...card }) {
  if (rows.length === 0) return null
  return (
    <div className="flex flex-col gap-1.5">
      <div className="text-[11px] font-semibold uppercase tracking-wide text-muted">{title} ({rows.length})</div>
      <ul className="flex flex-col gap-2">
        {rows.map((quest) => <QuestCard key={quest.id} quest={quest} {...card} />)}
      </ul>
    </div>
  )
}

// Objetivos pessoais: só o jogador (e o dono da aventura, que apenas lê) vê.
function Goals({ adventureId, goals, otherGoals, busy, onRun }) {
  const [text, setText] = useState('')
  const submit = (event) => {
    event.preventDefault()
    const title = text.trim()
    if (!title || busy) return
    onRun(async () => {
      const next = await addGoal(adventureId, { title })
      setText('')
      return next
    })
  }
  return (
    <div className="flex flex-col gap-1.5">
      <div className="text-[11px] font-semibold uppercase tracking-wide text-muted">Meus objetivos</div>
      <p className="text-[11px] text-muted">Anotações suas: os outros jogadores não veem.</p>
      {goals.length > 0 && (
        <ul className="flex flex-col gap-1">
          {goals.map((goal) => {
            const done = goal.status === 'completed'
            return (
              <li key={goal.id} className="flex items-center justify-between gap-2 rounded-lg bg-elevated px-2 py-1.5">
                <label className="flex min-w-0 items-center gap-2">
                  <input
                    type="checkbox"
                    checked={done}
                    disabled={busy}
                    onChange={(e) => onRun(() => finishGoal(adventureId, goal.id, e.target.checked))}
                  />
                  <span className={`min-w-0 break-words ${done ? 'text-muted line-through' : ''}`}>{goal.title}</span>
                </label>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onRun(() => deleteGoal(adventureId, goal.id))}
                  className="shrink-0 text-[11px] text-danger-300 hover:underline disabled:opacity-40"
                >
                  apagar
                </button>
              </li>
            )
          })}
        </ul>
      )}
      <form className="flex gap-1" onSubmit={submit}>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={120}
          placeholder="novo objetivo pessoal"
          aria-label="Novo objetivo pessoal"
          className="min-w-0 flex-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
        />
        <button
          type="submit"
          disabled={busy || !text.trim()}
          className="rounded-lg bg-accent-pri px-2 py-1 text-[11px] font-semibold text-canvas disabled:opacity-40"
        >
          +
        </button>
      </form>
      {otherGoals.length > 0 && (
        <div className="flex flex-col gap-1">
          <div className="text-[11px] text-muted">Objetivos dos jogadores</div>
          <ul className="flex flex-col gap-1 text-[11px]">
            {otherGoals.map((goal) => (
              <li key={goal.id} className="flex justify-between gap-2">
                <span className={goal.status === 'completed' ? 'text-muted line-through' : ''}>{goal.title}</span>
                <span className="shrink-0 text-muted">{goal.owner_user}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export default function QuestPanel({ adventureId, quests, triggers, busy, packOn, onRun, owner = false }) {
  const [query, setQuery] = useState('')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [status, setStatus] = useState('planned')
  const [stagesText, setStagesText] = useState('')
  const [useTrigger, setUseTrigger] = useState(false)
  const [fact, setFact] = useState('hp')
  const [op, setOp] = useState('lte')
  const [amount, setAmount] = useState('5')
  const [name, setName] = useState('')
  const [who, setWho] = useState('')
  const [stat, setStat] = useState('trust')
  const [thenStatus, setThenStatus] = useState('available')

  const rows = Array.isArray(quests) ? quests : []
  const rules = Array.isArray(triggers) ? triggers : []
  const groups = questGroups(rows, query)
  const shared = rows.filter((quest) => !quest.personal).length
  const card = { adventureId, rules, owner, busy, onRun }

  const submit = (event) => {
    event.preventDefault()
    const nextTitle = title.trim()
    if (!nextTitle || busy) return
    const stages = stagesText.split(',').map((part) => part.trim()).filter(Boolean).map((part) => ({ title: part }))
    const body = {
      title: nextTitle,
      description: description.trim(),
      status,
      stages,
    }
    if (useTrigger) {
      const clause = { fact }
      if (fact === 'item') {
        if (!name.trim()) return
        clause.name = name.trim()
        clause.qty = 1
      } else if (fact === 'location') {
        if (!name.trim()) return
        clause.title = name.trim()
      } else if (fact === 'relation') {
        if (!who.trim() || amount === '' || Number.isNaN(Number(amount))) return
        clause.card_id = who.trim()
        clause.stat = stat
        clause.op = op
        clause.value = Number(amount)
      } else {
        if (amount === '' || Number.isNaN(Number(amount))) return
        clause.op = op
        clause.value = Number(amount)
      }
      body.triggers = [{ when: [clause], apply: [{ status: thenStatus }] }]
    }
    onRun(async () => {
      const next = await createQuest(adventureId, body)
      setTitle('')
      setDescription('')
      setStagesText('')
      setName('')
      setWho('')
      setUseTrigger(false)
      return next
    })
  }

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-subtle p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="font-semibold">Missões</div>
        <span className="text-[11px] text-muted">{packOn ? 'Pacote ligado' : 'Pacote desligado'}</span>
      </div>
      {!packOn && (
        <p className="text-[11px] text-muted">
          O pacote está desligado. As missões locais continuam salvas neste estado.
        </p>
      )}
      {needsSearch(rows.length, query) && (
        <SearchBox value={query} onChange={setQuery} placeholder="Buscar missões…" />
      )}
      {shared === 0 && <p className="text-[11px] text-muted">Nenhuma missão.</p>}
      {shared > 0 && query.trim() && Object.values(groups).every((list) => list.length === 0) && (
        <p className="text-[11px] text-muted">Nada com esse nome.</p>
      )}
      <Group title="Ativas" rows={groups.active} {...card} />
      <Group title="Disponíveis" rows={groups.available} {...card} />
      {owner && <Group title="Planejadas e ocultas" rows={groups.backstage} {...card} />}
      <Goals adventureId={adventureId} goals={groups.goals} otherGoals={owner ? groups.otherGoals : []} busy={busy} onRun={onRun} />
      {groups.closed.length > 0 && (
        <details className="group">
          <summary className="cursor-pointer text-[11px] font-semibold uppercase tracking-wide text-muted">
            Concluídas e falhadas ({groups.closed.length})
          </summary>
          <ul className="mt-2 flex flex-col gap-2">
            {groups.closed.map((quest) => <QuestCard key={quest.id} quest={quest} {...card} />)}
          </ul>
        </details>
      )}
      {owner && (
      <form className="flex flex-col gap-2" onSubmit={submit}>
        <div className="text-[11px] text-muted">Nova missão</div>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="título"
          className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
        />
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="descrição"
          rows={2}
          className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
        />
        <input
          value={stagesText}
          onChange={(e) => setStagesText(e.target.value)}
          placeholder="estágios, separados por vírgula"
          className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
        />
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
        >
          {Object.entries(STATUS_LABEL).map(([id, label]) => (
            <option key={id} value={id}>{label}</option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-[11px]">
          <input type="checkbox" checked={useTrigger} onChange={(e) => setUseTrigger(e.target.checked)} />
          Gatilho de estado
        </label>
        {useTrigger && (
          <div className="flex flex-col gap-1">
            <div className="flex gap-1">
              <select
                value={fact}
                onChange={(e) => {
                  const next = FACTS.find((row) => row.id === e.target.value)
                  setFact(e.target.value)
                  if (next?.op) setOp(next.op)
                }}
                className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
              >
                {FACTS.map((row) => <option key={row.id} value={row.id}>{row.label}</option>)}
              </select>
              {(fact === 'hp' || fact === 'gold' || fact === 'san' || fact === 'relation') && (
                <select
                  value={op}
                  onChange={(e) => setOp(e.target.value)}
                  className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
                >
                  {OPS.map((row) => <option key={row.id} value={row.id}>{row.label}</option>)}
                </select>
              )}
            </div>
            {fact === 'relation' && (
              <div className="flex gap-1">
                <input
                  value={who}
                  onChange={(e) => setWho(e.target.value)}
                  placeholder="personagem"
                  className="min-w-0 flex-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
                />
                <select
                  value={stat}
                  onChange={(e) => setStat(e.target.value)}
                  className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
                >
                  {REL_STATS.map((row) => <option key={row} value={row}>{({ trust: 'confiança', fear: 'medo', affinity: 'afinidade', relationship: 'relação', distrust: 'desconfiança', desire: 'desejo', boldness: 'ousadia' })[row] || row}</option>)}
                </select>
              </div>
            )}
            {(fact === 'item' || fact === 'location') && (
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={fact === 'item' ? 'nome do item' : 'nome do local'}
                className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
              />
            )}
            {(fact === 'hp' || fact === 'gold' || fact === 'san' || fact === 'relation') && (
              <input
                type="number"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
              />
            )}
            <select
              value={thenStatus}
              onChange={(e) => setThenStatus(e.target.value)}
              className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
            >
              {Object.entries(STATUS_LABEL).map(([id, label]) => (
                <option key={id} value={id}>{label}</option>
              ))}
            </select>
          </div>
        )}
        <button
          type="submit"
          disabled={busy || !title.trim()}
          className="rounded-lg bg-accent-pri px-2 py-1 text-[11px] font-semibold text-canvas disabled:opacity-40"
        >
          Criar missão
        </button>
      </form>
      )}
    </section>
  )
}
