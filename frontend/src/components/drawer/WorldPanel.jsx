import { useState } from 'react'
import {
  adjustFaction, createArc, createEvent, createFaction, deleteArc, deleteEvent, deleteFaction,
  revealArc, setArcStatus, setSimOptions, startEvent,
} from '../../api/quests.js'
import { applyAdventureWorld } from '../../api/world.js'
import RecentEdits from './RecentEdits.jsx'
import SaveAssistant from './SaveAssistant.jsx'
import WorldUpdate from './WorldUpdate.jsx'

const INPUT = 'rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri'
const BUTTON = 'rounded-lg bg-accent-pri px-2 py-0.5 text-[11px] font-semibold text-canvas disabled:opacity-40'
const LINK = 'text-[11px] text-danger-300 hover:underline disabled:opacity-40'

const ARC_STATUS = { active: 'Ativo', concluded: 'Concluído', failed: 'Perdido' }
const EVENT_STATUS = { idle: 'Parado', active: 'Em curso', completed: 'Concluído' }

function ArcRow({ arc, owner, spoilers, busy, onRun, adventureId }) {
  const secrets = Array.isArray(arc.secrets) ? arc.secrets : null
  const revealedIdx = Array.isArray(arc.revealed) ? arc.revealed : []
  // O dono recebe os segredos e os índices revelados; os outros, só o texto já revelado.
  const shown = secrets
    ? revealedIdx.map((i) => secrets[i]).filter(Boolean)
    : revealedIdx.filter((row) => typeof row === 'string')
  const hidden = secrets ? secrets.filter((_, i) => !revealedIdx.includes(i)) : []
  return (
    <li className="flex flex-col gap-1 rounded-lg bg-elevated p-2">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="font-semibold">{arc.title}</div>
          <div className="text-[11px] text-muted">{ARC_STATUS[arc.status] || arc.status}</div>
        </div>
        {owner && (
          <button type="button" disabled={busy} className={LINK}
            onClick={() => onRun(() => deleteArc(adventureId, arc.id))}>
            apagar
          </button>
        )}
      </div>
      {arc.theme && <p className="text-[11px] text-secondary">{arc.theme}</p>}
      {shown.map((line, i) => (
        <p key={`s${i}`} className="text-[11px] text-info">Revelado: {line}</p>
      ))}
      {owner && spoilers && hidden.map((line, i) => (
        <p key={`h${i}`} className="text-[11px] text-muted">Segredo: {line}</p>
      ))}
      {owner && (
        <div className="flex flex-wrap gap-1">
          {hidden.length > 0 && (
            <button type="button" disabled={busy} className={BUTTON}
              onClick={() => onRun(() => revealArc(adventureId, arc.id))}>
              Revelar próximo segredo
            </button>
          )}
          {arc.status === 'active' && (
            <button type="button" disabled={busy} className={BUTTON}
              onClick={() => onRun(() => setArcStatus(adventureId, arc.id, 'concluded'))}>
              Concluir
            </button>
          )}
          {arc.status !== 'active' && (
            <button type="button" disabled={busy} className={BUTTON}
              onClick={() => onRun(() => setArcStatus(adventureId, arc.id, 'active'))}>
              Reabrir
            </button>
          )}
        </div>
      )}
    </li>
  )
}

function EventRow({ event, owner, spoilers, busy, onRun, adventureId }) {
  return (
    <li className="flex flex-col gap-1 rounded-lg bg-elevated p-2">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="font-semibold">{event.title}</div>
          <div className="text-[11px] text-muted">
            {EVENT_STATUS[event.status] || event.status}
            {event.status !== 'idle' && ` · ${event.turns_done || 0}/${event.target_turns || 1} turnos`}
          </div>
        </div>
        {owner && (
          <button type="button" disabled={busy} className={LINK}
            onClick={() => onRun(() => deleteEvent(adventureId, event.id))}>
            apagar
          </button>
        )}
      </div>
      {owner && spoilers && event.beats && <p className="text-[11px] text-secondary">{event.beats}</p>}
      {owner && event.status !== 'active' && (
        <button type="button" disabled={busy} className={`${BUTTON} self-start`}
          onClick={() => onRun(() => startEvent(adventureId, event.id))}>
          Começar agora
        </button>
      )}
    </li>
  )
}

function FactionRow({ faction, owner, busy, onRun, adventureId }) {
  const rep = Number(faction.rep) || 0
  const pct = Math.round(((rep + 100) / 200) * 100)
  const tone = rep <= -20 ? 'bg-danger-600' : (rep >= 20 ? 'bg-accent-hov' : 'bg-accent-pri')
  return (
    <li className="flex flex-col gap-1 rounded-lg bg-elevated p-2">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="font-semibold">{faction.name}</div>
          <div className="text-[11px] text-muted">{faction.stage} · reputação {rep}</div>
        </div>
        {owner && (
          <button type="button" disabled={busy} className={LINK}
            onClick={() => onRun(() => deleteFaction(adventureId, faction.id))}>
            apagar
          </button>
        )}
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-surface">
        <div className={`h-full ${tone}`} style={{ width: `${pct}%` }} />
      </div>
      {faction.description && <p className="text-[11px] text-secondary">{faction.description}</p>}
      {(faction.members || []).length > 0 && (
        <p className="text-[11px] text-muted">Membros: {faction.members.join(', ')}</p>
      )}
      {owner && (
        <div className="flex gap-1">
          {[-20, -5, 5, 20].map((delta) => (
            <button key={delta} type="button" disabled={busy} className={BUTTON}
              onClick={() => onRun(() => adjustFaction(adventureId, faction.id, delta))}>
              {delta > 0 ? `+${delta}` : delta}
            </button>
          ))}
        </div>
      )}
    </li>
  )
}

export default function WorldPanel({ adventureId, view, busy, onRun }) {
  const owner = !!view?.owner
  const arcs = Array.isArray(view?.arcs) ? view.arcs : []
  const events = Array.isArray(view?.events) ? view.events : []
  const factions = Array.isArray(view?.factions) ? view.factions : []
  const [factionName, setFactionName] = useState('')
  const [factionDescription, setFactionDescription] = useState('')
  const [factionMembers, setFactionMembers] = useState('')
  const [worldText, setWorldText] = useState('')
  const [worldOpen, setWorldOpen] = useState(false)
  // Quem é dono e também joga não lê os segredos sem querer.
  const [spoilers, setSpoilers] = useState(false)
  const [worldError, setWorldError] = useState('')
  const modes = Array.isArray(view?.modes) ? view.modes : []
  const [arcTitle, setArcTitle] = useState('')
  const [arcTheme, setArcTheme] = useState('')
  const [arcSecrets, setArcSecrets] = useState('')
  const [arcQuests, setArcQuests] = useState('0')
  const [eventTitle, setEventTitle] = useState('')
  const [eventBeats, setEventBeats] = useState('')
  const [eventTurns, setEventTurns] = useState('3')

  if (!owner && arcs.length === 0 && events.length === 0 && factions.length === 0) return null

  const applyWorld = () => {
    let config
    try {
      config = JSON.parse(worldText || '{}')
    } catch (err) {
      setWorldError(`JSON inválido: ${err.message}`)
      return
    }
    setWorldError('')
    onRun(async () => {
      const next = await applyAdventureWorld(adventureId, config)
      setWorldText('')
      setWorldOpen(false)
      return next
    })
  }

  const addFaction = (e) => {
    e.preventDefault()
    if (!factionName.trim() || busy) return
    onRun(async () => {
      const next = await createFaction(adventureId, {
        name: factionName.trim(),
        description: factionDescription.trim(),
        members: factionMembers.split(',').map((part) => part.trim()).filter(Boolean),
      })
      setFactionName('')
      setFactionDescription('')
      setFactionMembers('')
      return next
    })
  }

  const addArc = (e) => {
    e.preventDefault()
    if (!arcTitle.trim() || busy) return
    onRun(async () => {
      const next = await createArc(adventureId, {
        title: arcTitle.trim(),
        theme: arcTheme.trim(),
        min_quests: Math.max(0, Number(arcQuests) || 0),
        secrets: arcSecrets.split('\n').map((line) => line.trim()).filter(Boolean),
      })
      setArcTitle('')
      setArcTheme('')
      setArcSecrets('')
      return next
    })
  }

  const addEvent = (e) => {
    e.preventDefault()
    if (!eventTitle.trim() || !eventBeats.trim() || busy) return
    onRun(async () => {
      const next = await createEvent(adventureId, {
        title: eventTitle.trim(),
        beats: eventBeats.trim(),
        target_turns: Math.max(1, Math.min(20, Number(eventTurns) || 3)),
      })
      setEventTitle('')
      setEventBeats('')
      return next
    })
  }

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-subtle p-3">
      <div className="font-semibold">Mundo</div>
      <p className="text-[11px] text-muted">
        Facções reagem à sua reputação. Arcos guardam segredos que o narrador só insinua até
        serem revelados. Eventos conduzem a cena por alguns turnos e podem ser disparados por gatilhos.
      </p>

      {modes.length > 0 && (
        <label className="flex flex-col gap-1 text-[11px] text-muted">
          Modo de jogo
          <select
            value={view?.mode || ''}
            disabled={busy || !owner}
            onChange={(e) => onRun(() => setSimOptions(adventureId, { mode: e.target.value }))}
            className={INPUT}
          >
            {modes.map((row) => (
              <option key={row.id} value={row.id}>{row.name}</option>
            ))}
          </select>
          {modes.find((row) => row.id === view?.mode)?.description && (
            <span>{modes.find((row) => row.id === view?.mode).description}</span>
          )}
          <span>Vale para inimigos que surgirem daqui em diante.</span>
        </label>
      )}

      {owner && (arcs.length > 0 || events.length > 0) && (
        <label className="flex items-center gap-2 text-[11px] text-muted">
          <input type="checkbox" checked={spoilers} onChange={(e) => setSpoilers(e.target.checked)} />
          Mostrar segredos dos arcos e roteiro dos eventos
        </label>
      )}

      {factions.length === 0 && <p className="text-[11px] text-muted">Nenhuma facção.</p>}
      <ul className="flex flex-col gap-2">
        {factions.map((faction) => (
          <FactionRow key={faction.id} faction={faction} owner={owner} busy={busy} onRun={onRun} adventureId={adventureId} />
        ))}
      </ul>

      {arcs.length === 0 && <p className="text-[11px] text-muted">Nenhum arco.</p>}
      <ul className="flex flex-col gap-2">
        {arcs.map((arc) => (
          <ArcRow key={arc.id} arc={arc} owner={owner} spoilers={spoilers} busy={busy} onRun={onRun} adventureId={adventureId} />
        ))}
      </ul>

      {events.length === 0 && <p className="text-[11px] text-muted">Nenhum evento.</p>}
      <ul className="flex flex-col gap-2">
        {events.map((event) => (
          <EventRow key={event.id} event={event} owner={owner} spoilers={spoilers} busy={busy} onRun={onRun} adventureId={adventureId} />
        ))}
      </ul>

      {owner && <WorldUpdate adventureId={adventureId} busy={busy} onRun={onRun} refreshKey={view} />}
      {owner && <SaveAssistant adventureId={adventureId} busy={busy} onRun={onRun} />}
      {owner && <RecentEdits adventureId={adventureId} busy={busy} onRun={onRun} refreshKey={view} />}

      {owner && (
        <form className="flex flex-col gap-2" onSubmit={addFaction}>
          <div className="text-[11px] text-muted">Nova facção</div>
          <input value={factionName} onChange={(e) => setFactionName(e.target.value)} placeholder="nome" className={INPUT} />
          <input value={factionDescription} onChange={(e) => setFactionDescription(e.target.value)}
            placeholder="o que querem" className={INPUT} />
          <input value={factionMembers} onChange={(e) => setFactionMembers(e.target.value)}
            placeholder="membros (nomes dos personagens), separados por vírgula" className={INPUT} />
          <button type="submit" disabled={busy || !factionName.trim()} className={BUTTON}>Criar facção</button>
        </form>
      )}

      {owner && (
        <form className="flex flex-col gap-2" onSubmit={addArc}>
          <div className="text-[11px] text-muted">Novo arco</div>
          <input value={arcTitle} onChange={(e) => setArcTitle(e.target.value)} placeholder="título" className={INPUT} />
          <input value={arcTheme} onChange={(e) => setArcTheme(e.target.value)} placeholder="tema ou premissa" className={INPUT} />
          <textarea value={arcSecrets} onChange={(e) => setArcSecrets(e.target.value)} rows={2}
            placeholder="segredos, um por linha" className={INPUT} />
          <label className="flex items-center gap-2 text-[11px] text-muted">
            Conclui após
            <input type="number" min="0" max="20" value={arcQuests}
              onChange={(e) => setArcQuests(e.target.value)} className={`${INPUT} w-16`} />
            missões do arco (0 = manual)
          </label>
          <button type="submit" disabled={busy || !arcTitle.trim()} className={BUTTON}>Criar arco</button>
        </form>
      )}

      {owner && (
        <div className="flex flex-col gap-2">
          <button type="button" className="self-start text-[11px] text-info hover:underline"
            onClick={() => setWorldOpen((v) => !v)}>
            {worldOpen ? 'Fechar JSON de mundo' : 'Aplicar JSON de mundo a esta aventura'}
          </button>
          {worldOpen && (
            <>
              <textarea value={worldText} onChange={(e) => setWorldText(e.target.value)} rows={8}
                spellCheck={false} placeholder="{ }" className={`${INPUT} font-mono`} />
              <p className="text-[11px] text-muted">
                Mesmo formato das regras do mundo no cenário. O que já existe não é duplicado.
              </p>
              {worldError && <p className="text-[11px] text-danger-300">{worldError}</p>}
              <button type="button" disabled={busy || !worldText.trim()} className={BUTTON} onClick={applyWorld}>
                Aplicar
              </button>
            </>
          )}
        </div>
      )}

      {owner && (
        <form className="flex flex-col gap-2" onSubmit={addEvent}>
          <div className="text-[11px] text-muted">Novo evento narrativo</div>
          <input value={eventTitle} onChange={(e) => setEventTitle(e.target.value)} placeholder="título" className={INPUT} />
          <textarea value={eventBeats} onChange={(e) => setEventBeats(e.target.value)} rows={3}
            placeholder="o que deve acontecer na cena" className={INPUT} />
          <label className="flex items-center gap-2 text-[11px] text-muted">
            Dura
            <input type="number" min="1" max="20" value={eventTurns}
              onChange={(e) => setEventTurns(e.target.value)} className={`${INPUT} w-16`} />
            turnos
          </label>
          <button type="submit" disabled={busy || !eventTitle.trim() || !eventBeats.trim()} className={BUTTON}>
            Criar evento
          </button>
        </form>
      )}
    </section>
  )
}
