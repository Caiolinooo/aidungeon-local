import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import {
  addCompanion, choosePremade, chooseTrait, dropTrait, forgetPower, getAchievements, removeCompanion, setEnding,
  spendAttribute,
} from '../../api/character.js'
import SearchBox from './SearchBox.jsx'
import { matchesQuery, needsSearch } from './listSearch.js'
import { achievementBadges } from './simTabView.js'
import { LEVEL_UP_EVENT, traitLocks } from '../levelUpView.js'

const INPUT = 'rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri'
const BUTTON = 'rounded-lg bg-accent-pri px-2 py-0.5 text-[11px] font-semibold text-canvas disabled:opacity-40'
const LINK = 'text-[11px] text-danger-300 hover:underline disabled:opacity-40'
const ABILITY_LABEL = { str: 'FOR', dex: 'DES', con: 'CON', int: 'INT', wis: 'SAB', cha: 'CAR' }
const ENDING_LABEL = { win: 'Vitória', lose: 'Derrota', end: 'Fim' }
const BAND_LABEL = { weak: 'Fraco', normal: 'Normal', tough: 'Forte' }

function Bar({ value, max, color }) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0
  return (
    <div className="h-2 overflow-hidden rounded-full bg-elevated">
      <div className="h-full bg-accent-pri" style={{ width: `${pct}%`, ...(color ? { background: color } : {}) }} />
    </div>
  )
}

function abilityLabel(view, key) {
  return view?.attribute_names?.[key]?.short || ABILITY_LABEL[key] || key.toUpperCase()
}

function bonusLabel(bonus) {
  const sign = bonus.value > 0 ? '+' : ''
  const names = { armor: 'CA', attack: 'ataque', damage: 'dano' }
  return `${names[bonus.type] || bonus.target || bonus.type} ${sign}${bonus.value}`
}

export function EndingBanner({ adventureId, view, busy, onRun }) {
  const ended = view?.ended
  if (!ended) return null
  return (
    <div className="flex items-center justify-between gap-2 rounded-xl border border-warn-200 p-3">
      <div>
        <div className="font-semibold">Fim de jogo: {ended.name || ENDING_LABEL[ended.result]}</div>
        {ended.text && <div className="text-[11px] text-muted">{ended.text}</div>}
        <div className="text-[11px] text-muted">Novas ações ficam bloqueadas até reabrir.</div>
      </div>
      {view.owner && (
        <button type="button" disabled={busy} className={BUTTON}
          onClick={() => onRun(() => setEnding(adventureId, { reopen: true }))}>
          Reabrir
        </button>
      )}
    </div>
  )
}

function Progress({ adventureId, view, actor, busy, onRun }) {
  const progress = view?.progress
  if (!progress) return null
  const points = progress.points || {}
  const abilities = Object.keys(actor?.abilities || {})
  const canEvolve = points.attribute > 0 || points.trait > 0 || (progress.titles || []).length > 1
  return (
    <div className="flex flex-col gap-1">
      <div className="flex justify-between text-[11px]">
        <span className="font-semibold">
          Nível {progress.level}{progress.title ? ` · ${progress.title}` : ''}
        </span>
        <span className="text-muted">
          {progress.next_xp != null ? `${progress.xp}/${progress.next_xp} XP` : `${progress.xp} XP (máximo)`}
        </span>
      </div>
      {progress.next_xp != null && <Bar value={progress.xp} max={progress.next_xp} />}
      {canEvolve && (
        <button type="button" className={`${BUTTON} self-start`}
          onClick={() => window.dispatchEvent(new Event(LEVEL_UP_EVENT))}>
          {points.attribute > 0 || points.trait > 0 ? 'Evoluir' : 'Trocar título'}
        </button>
      )}
      {points.attribute > 0 && (
        <div className="flex flex-col gap-1">
          <span className="text-[11px] text-info">{points.attribute} ponto(s) de atributo para gastar</span>
          <div className="flex flex-wrap gap-1">
            {abilities.map((key) => (
              <button key={key} type="button" disabled={busy}
                className="rounded-full border border-subtle px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-40"
                onClick={() => onRun(() => spendAttribute(adventureId, key))}>
                {abilityLabel(view, key)} {actor.abilities[key]} +
              </button>
            ))}
          </div>
        </div>
      )}
      {points.trait > 0 && (
        <span className="text-[11px] text-info">{points.trait} traço(s) novo(s) para escolher abaixo</span>
      )}
    </div>
  )
}

function Resources({ view }) {
  const rows = view?.resources || []
  if (!rows.length) return null
  return (
    <div className="flex flex-col gap-1">
      {rows.map((row) => (
        <div key={row.name}>
          <div className="flex justify-between text-[11px] text-muted">
            <span>{row.name}</span>
            <span>
              {row.value}/{row.max}
              {row.recharge > 0 && ` · +${row.recharge} por turno`}
            </span>
          </div>
          <Bar value={row.value} max={row.max} color={row.color || undefined} />
          {row.usage && <p className="mt-0.5 text-[11px] text-muted">{row.usage}</p>}
        </div>
      ))}
    </div>
  )
}

function Traits({ adventureId, view, busy, onRun, query = '' }) {
  const data = view?.traits
  const [picks, setPicks] = useState({})
  if (!data || !(data.catalog || []).length) return null
  const chosen = new Set((data.chosen || []).map((name) => name.toLowerCase()))
  const pointsLeft = data.points?.trait || 0
  const found = (row) => matchesQuery(query, row.name, row.description, row.powers)
  const catalog = (data.catalog || []).filter(found)
  const locks = traitLocks(view)
  return (
    <div className="flex flex-col gap-2">
      <div className="text-[11px] text-muted">Traços</div>
      {(data.categories || []).map((category) => {
        const mine = catalog.filter((row) => row.category === category.id && chosen.has(row.name.toLowerCase()))
        const open = catalog.filter((row) => row.category === category.id && !chosen.has(row.name.toLowerCase()))
        // A escolha grátis conta os traços que o personagem tem, não só os que a busca mostra.
        const taken = (data.catalog || []).filter((row) => row.category === category.id && chosen.has(row.name.toLowerCase())).length
        const canPick = open.length > 0 && (taken < (category.start || 0) || pointsLeft > 0)
        const pick = picks[category.id] || ''
        const detail = open.find((row) => row.name === pick)
        if (query.trim() && mine.length === 0 && !canPick) return null
        return (
          <div key={category.id} className="flex flex-col gap-1">
            <div className="text-[11px] font-semibold">{category.name}</div>
            {mine.map((row) => (
              <div key={row.name} className="flex items-start justify-between gap-2 rounded-lg bg-elevated p-2">
                <div>
                  <div>{row.name}</div>
                  {row.description && <div className="text-[11px] text-muted">{row.description}</div>}
                </div>
                {view.owner && (
                  <button type="button" disabled={busy} className={LINK}
                    onClick={() => onRun(() => dropTrait(adventureId, row.name))}>
                    remover
                  </button>
                )}
              </div>
            ))}
            {canPick && (
              <div className="flex flex-col gap-1">
                <div className="flex gap-1">
                  <select value={pick} className={`${INPUT} min-w-0 flex-1`}
                    onChange={(e) => setPicks({ ...picks, [category.id]: e.target.value })}>
                    <option value="">Escolher {category.name.toLowerCase()}…</option>
                    {open.map((row) => (
                      <option key={row.name} value={row.name} disabled={Boolean(locks[row.name])}>
                        {row.name}{locks[row.name] ? ` (${locks[row.name]})` : ''}
                      </option>
                    ))}
                  </select>
                  <button type="button" disabled={busy || !pick || Boolean(locks[pick])} className={BUTTON}
                    onClick={() => onRun(() => chooseTrait(adventureId, pick))}>
                    Escolher
                  </button>
                </div>
                {detail && (
                  <p className="text-[11px] text-muted">
                    {detail.description}
                    {detail.powers?.length > 0 && ` Poderes: ${detail.powers.join(', ')}.`}
                    {detail.items?.length > 0 && ` Itens: ${detail.items.map((item) => item.name).join(', ')}.`}
                  </p>
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

function Premade({ adventureId, view, busy, onRun }) {
  const data = view?.premade
  const [pick, setPick] = useState('')
  if (!data || !(data.options || []).length) return null
  if (data.chosen) {
    return <div className="text-[11px] text-muted">Personagem pronto: <span className="text-primary">{data.chosen}</span></div>
  }
  if (!data.can_choose) return null
  const detail = data.options.find((row) => row.name === pick)
  return (
    <div className="flex flex-col gap-1">
      <div className="text-[11px] text-muted">
        {data.custom_allowed ? 'Começar com um personagem pronto (opcional)' : 'Escolha seu personagem'}
      </div>
      <div className="flex gap-1">
        <select value={pick} onChange={(e) => setPick(e.target.value)} className={`${INPUT} min-w-0 flex-1`}>
          <option value="">Personagens prontos…</option>
          {data.options.map((row) => (
            <option key={row.name} value={row.name}>{row.name}</option>
          ))}
        </select>
        <button type="button" disabled={busy || !pick} className={BUTTON}
          onClick={() => onRun(() => choosePremade(adventureId, pick))}>
          Usar
        </button>
      </div>
      {detail && (
        <p className="text-[11px] text-muted">
          {detail.description}
          {detail.backstory && ` ${detail.backstory}`}
          {detail.traits?.length > 0 && ` Traços: ${detail.traits.join(', ')}.`}
          {Object.keys(detail.attributes || {}).length > 0 &&
            ` Atributos: ${Object.entries(detail.attributes).map(([k, v]) => `${abilityLabel(view, k)} ${v}`).join(', ')}.`}
          {detail.items?.length > 0 && ` Itens: ${detail.items.map((item) => item.name).join(', ')}.`}
        </p>
      )}
    </div>
  )
}

function Powers({ adventureId, view, busy, onRun, query = '' }) {
  const rows = (view?.traits?.powers || [])
    .filter((power) => matchesQuery(query, power.name, power.description, power.damage_type))
  if (!rows.length) return null
  return (
    <div className="flex flex-col gap-1">
      <div className="text-[11px] text-muted">Poderes (cite o nome na sua ação para usar)</div>
      <ul className="flex flex-col gap-1">
        {rows.map((power) => (
          <li key={power.name} className="rounded-lg bg-elevated p-2">
            <div className="flex justify-between">
              <span className="font-semibold">
                {power.name}
                {power.learned && <span className="font-normal text-[11px] text-info"> · aprendido</span>}
              </span>
              <span className={power.ready_in ? 'text-[11px] text-muted' : 'text-[11px] text-info'}>
                {power.ready_in ? `recarrega em ${power.ready_in}` : 'pronto'}
              </span>
            </div>
            {power.description && <div className="text-[11px] text-muted">{power.description}</div>}
            <div className="text-[11px] text-muted">
              {[
                power.bonus ? `+${power.bonus} na rolagem` : '',
                power.damage ? `dano extra ${power.damage}` : '',
                power.heal ? `cura ${power.heal}` : '',
                power.cooldown ? `recarga ${power.cooldown} turnos` : '',
                power.cost ? `custa ${power.cost.amount} de ${power.cost.resource}` : '',
                power.damage_type ? `dano ${power.damage_type}` : '',
              ].filter(Boolean).join(' · ')}
            </div>
            {power.learned && (
              <button type="button" disabled={busy} className={LINK}
                onClick={() => onRun(() => forgetPower(adventureId, power.name))}>
                esquecer
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

function Party({ adventureId, view, busy, onRun }) {
  const [cards, setCards] = useState([])
  const [cardId, setCardId] = useState('')
  const [band, setBand] = useState('normal')
  const members = view?.party || []
  useEffect(() => {
    let alive = true
    api.listCards(adventureId)
      .then((rows) => { if (alive) setCards(Array.isArray(rows) ? rows : rows?.cards || []) })
      .catch(() => {})
    return () => { alive = false }
  }, [adventureId, members.length])
  const inParty = new Set(members.map((row) => String(row.card_id)))
  const options = cards.filter((card) => card.type === 'character' && !card.player_username && !inParty.has(String(card.id)))
  return (
    <div className="flex flex-col gap-1">
      <div className="text-[11px] text-muted">Grupo</div>
      {members.length === 0 && <p className="text-[11px] text-muted">Ninguém viaja com você.</p>}
      {members.map((row) => (
        <div key={row.key} className="flex items-center justify-between gap-2">
          <span>
            {row.name}
            {row.hp != null && <span className="text-muted"> · PV {row.hp}/{row.hp_max}{row.down ? ' · caído' : ''}</span>}
          </span>
          <button type="button" disabled={busy} className={LINK}
            onClick={() => onRun(() => removeCompanion(adventureId, row.key))}>
            dispensar
          </button>
        </div>
      ))}
      {options.length > 0 && (
        <div className="flex gap-1">
          <select value={cardId} onChange={(e) => setCardId(e.target.value)} className={`${INPUT} min-w-0 flex-1`}>
            <option value="">Chamar alguém para o grupo…</option>
            {options.map((card) => (
              <option key={card.id} value={card.id}>{card.title}</option>
            ))}
          </select>
          {view?.pack && (
            <select value={band} onChange={(e) => setBand(e.target.value)} className={INPUT}>
              {Object.entries(BAND_LABEL).map(([key, label]) => (
                <option key={key} value={key}>{label}</option>
              ))}
            </select>
          )}
          <button type="button" disabled={busy || !cardId} className={BUTTON}
            onClick={() => onRun(async () => {
              const next = await addCompanion(adventureId, cardId, band)
              setCardId('')
              return next
            })}>
            +
          </button>
        </div>
      )}
    </div>
  )
}

// Conquistas do jogador (valem para todas as aventuras): uma linha de selos.
function Achievements() {
  const [data, setData] = useState(null)
  useEffect(() => {
    let alive = true
    getAchievements().then((next) => { if (alive) setData(next) }).catch(() => {})
    return () => { alive = false }
  }, [])
  const badges = achievementBadges(data)
  if (badges.length === 0) return null
  return (
    <div className="flex flex-col gap-1">
      <div className="text-[11px] text-muted">
        Conquistas {badges.filter((row) => row.unlocked).length}/{badges.length}
      </div>
      <ul className="flex flex-wrap gap-1">
        {badges.map((row) => (
          <li
            key={row.id}
            title={row.hint}
            className={`rounded-full border px-2 py-0.5 text-[11px] ${
              row.unlocked ? 'border-accent-pri/60 bg-accent-pri/10 text-primary' : 'border-subtle text-muted'
            }`}
          >
            {row.unlocked ? '★ ' : ''}{row.title}{row.progress ? ` ${row.progress}` : ''}
          </li>
        ))}
      </ul>
    </div>
  )
}

function EndControls({ adventureId, view, busy, onRun }) {
  const [result, setResult] = useState('win')
  if (!view?.owner || view?.ended) return null
  return (
    <details className="text-[11px] text-muted">
      <summary className="cursor-pointer">Encerrar a aventura</summary>
      <div className="mt-1 flex gap-1">
        <select value={result} onChange={(e) => setResult(e.target.value)} className={INPUT}>
          {Object.entries(ENDING_LABEL).map(([key, label]) => (
            <option key={key} value={key}>{label}</option>
          ))}
        </select>
        <button type="button" disabled={busy} className={BUTTON}
          onClick={() => onRun(() => setEnding(adventureId, { result }))}>
          Encerrar
        </button>
      </div>
      <p className="mt-1">O narrador fecha a história no próximo turno; depois disso as ações ficam bloqueadas.</p>
    </details>
  )
}

export default function CharacterPanel({ adventureId, view, busy, onRun }) {
  const [query, setQuery] = useState('')
  const actor = view?.actor
  if (!actor) {
    // Sem personagem ainda (nenhum turno): só a escolha de um pronto, se o mundo tiver.
    if (!(view?.pack || view?.life?.enabled) || !view?.premade?.can_choose) return null
    return (
      <section className="flex flex-col gap-3 rounded-xl border border-subtle p-3">
        <Premade adventureId={adventureId} view={view} busy={busy} onRun={onRun} />
      </section>
    )
  }
  return (
    <section className="flex flex-col gap-3 rounded-xl border border-subtle p-3">
      <Premade adventureId={adventureId} view={view} busy={busy} onRun={onRun} />
      <Progress adventureId={adventureId} view={view} actor={actor} busy={busy} onRun={onRun} />
      <Resources view={view} />
      {needsSearch((view?.traits?.catalog || []).length + (view?.traits?.powers || []).length, query) && (
        <SearchBox value={query} onChange={setQuery} placeholder="Buscar traços e poderes…" />
      )}
      <Traits adventureId={adventureId} view={view} busy={busy} onRun={onRun} query={query} />
      <Powers adventureId={adventureId} view={view} busy={busy} onRun={onRun} query={query} />
      <Party adventureId={adventureId} view={view} busy={busy} onRun={onRun} />
      <Achievements />
      <EndControls adventureId={adventureId} view={view} busy={busy} onRun={onRun} />
    </section>
  )
}

export { abilityLabel, bonusLabel }
