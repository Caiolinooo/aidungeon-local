import { useEffect, useState } from 'react'
import { Users, X } from 'lucide-react'
import { api } from '../api.js'
import * as coopApi from '../api/coop.js'
import { SEAT_OPTIONS, TIMER_OPTIONS, seatsText, timerLabel } from './coopTable.js'
import Modal from './Modal.jsx'
import { Field, SectionTitle, SettingRow, Switch, btnPrimary, inputCls } from './modalUi.jsx'
import { useToast } from './Toast.jsx'

const SHARE_ERRORS = {
  user_not_found: 'Usuário não encontrado',
  already_shared: 'Este usuário já participa da aventura',
  cannot_share_owner: 'Não é possível compartilhar com o dono',
  table_full: 'A mesa está cheia. Aumente o limite de lugares para convidar mais gente.',
}

function shareErrorText(e) {
  const fallback = SHARE_ERRORS[e?.code]
  const msg = e?.message || ''
  if (fallback && (!msg || msg === e.code || msg.startsWith('A requisição falhou'))) return fallback
  return msg || fallback || 'Não foi possível compartilhar'
}

// Modal de compartilhamento: participantes, adicionar/remover, jogo por turno e
// as regras da mesa (lugares, tempo da vez, combate entre jogadores).
export default function ShareModal({ adventureId, owner, onClose, onChanged }) {
  const toast = useToast()
  const [sharing, setSharing] = useState(null)
  const [username, setUsername] = useState('')
  const [busy, setBusy] = useState(false)
  const [savingTurn, setSavingTurn] = useState(false)
  const [savingDm, setSavingDm] = useState(false)
  const [table, setTable] = useState(null)
  const [savingTable, setSavingTable] = useState(false)

  // Leitura passiva: abrir este modal não conta como presença na rodada.
  const loadTable = () => coopApi.getCoop(adventureId, { passive: true })
    .then((view) => { setTable(view); return view })
    .catch(() => null)

  useEffect(() => {
    let cancelled = false
    coopApi.getCoop(adventureId, { passive: true })
      .then((view) => { if (!cancelled) setTable(view) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [adventureId])

  const setRule = async (cfg) => {
    if (savingTable) return
    setSavingTable(true)
    try {
      setTable(await coopApi.setCoop(adventureId, cfg))
    } catch (e) {
      toast(e.message || 'Não foi possível mudar a regra da mesa')
    } finally {
      setSavingTable(false)
    }
  }

  useEffect(() => {
    let cancelled = false
    api.getSharing(adventureId)
      .then((dict) => { if (!cancelled) setSharing(dict) })
      .catch((e) => { if (!cancelled) toast(shareErrorText(e)) })
    return () => { cancelled = true }
  }, [adventureId, toast])

  const apply = (dict) => {
    setSharing(dict)
    onChanged?.(dict)
  }

  const add = async () => {
    const name = username.trim()
    if (!name || busy) return
    setBusy(true)
    try {
      const dict = await api.shareAdventure(adventureId, name)
      setUsername('')
      apply(dict)
      loadTable()
    } catch (e) {
      toast(shareErrorText(e))
    } finally {
      setBusy(false)
    }
  }

  const remove = async (name) => {
    if (busy) return
    setBusy(true)
    try {
      apply(await api.unshareAdventure(adventureId, name))
      loadTable()
    } catch (e) {
      toast(shareErrorText(e))
    } finally {
      setBusy(false)
    }
  }

  const toggleTurn = async () => {
    if (!sharing || savingTurn) return
    const next = !sharing.turn_mode
    setSavingTurn(true)
    try {
      const updated = await api.updateAdventure(adventureId, { turn_mode: next })
      let dict = {
        ...sharing,
        owner: updated?.owner ?? sharing.owner,
        turn_mode: updated?.turn_mode ?? next,
        turn_user: updated?.turn_user ?? sharing.turn_user,
        dm_mode: updated?.dm_mode ?? sharing.dm_mode,
        shares: updated?.shares ?? sharing.shares,
      }
      try {
        dict = await api.getSharing(adventureId)
      } catch { /* o PATCH já trouxe turn_mode / turn_user */ }
      apply(dict)
    } catch (e) {
      toast(e.message)
    } finally {
      setSavingTurn(false)
    }
  }

  const toggleDm = async () => {
    if (!sharing || savingDm) return
    const next = !sharing.dm_mode
    setSavingDm(true)
    try {
      const updated = await api.updateAdventure(adventureId, { dm_mode: next })
      let dict = {
        ...sharing,
        owner: updated?.owner ?? sharing.owner,
        turn_mode: updated?.turn_mode ?? sharing.turn_mode,
        turn_user: updated?.turn_user ?? sharing.turn_user,
        dm_mode: updated?.dm_mode ?? next,
        shares: updated?.shares ?? sharing.shares,
      }
      try {
        dict = await api.getSharing(adventureId)
      } catch { /* o PATCH já trouxe dm_mode */ }
      apply(dict)
    } catch (e) {
      toast(e.message)
    } finally {
      setSavingDm(false)
    }
  }

  const ownerName = sharing?.owner || owner || ''
  const tableOwner = Boolean(table?.me?.is_owner)
  const seen = new Set()
  const listed = []
  if (ownerName) {
    seen.add(ownerName)
    listed.push({ name: ownerName, role: 'owner' })
  }
  for (const name of sharing?.shares ?? []) {
    if (!name || seen.has(name)) continue
    seen.add(name)
    listed.push({ name, role: 'share' })
  }
  for (const name of sharing?.participants ?? []) {
    if (!name || seen.has(name)) continue
    seen.add(name)
    listed.push({ name, role: 'member' })
  }

  const card = 'rounded-xl border border-subtle bg-surface/60 p-3'
  const selectCls = 'min-h-11 shrink-0 rounded-lg border border-subtle bg-elevated px-2 text-sm text-primary outline-none focus:border-accent-pri disabled:opacity-50 sm:min-h-10'
  return (
    <Modal title="Compartilhar aventura" icon={Users} onClose={onClose} minimizable>
      <div className="flex flex-col gap-5">
        <section>
          <SectionTitle>Quem está na mesa</SectionTitle>
          <ul className="flex max-h-52 flex-col gap-1.5 overflow-y-auto">
            {!sharing && listed.length === 0 ? (
              <li className="text-sm text-muted">Carregando…</li>
            ) : listed.length === 0 ? (
              <li className="text-sm text-muted">Nenhum participante.</li>
            ) : listed.map((p) => (
              <li
                key={`${p.role}-${p.name}`}
                className="flex min-h-11 items-center justify-between gap-2 rounded-lg border border-subtle bg-surface/60 pl-3 pr-1"
              >
                <span className="truncate text-sm text-primary">{p.name}</span>
                {p.role === 'owner' ? (
                  <span className="mr-2 shrink-0 rounded bg-zinc-700 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-zinc-300">
                    dono
                  </span>
                ) : p.role === 'share' ? (
                  <button
                    type="button"
                    onClick={() => remove(p.name)}
                    disabled={busy}
                    aria-label={`Remover ${p.name}`}
                    title={`Remover ${p.name}`}
                    className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted transition hover:bg-zinc-700 hover:text-primary disabled:opacity-40"
                  >
                    <X className="h-4 w-4" aria-hidden="true" />
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </section>

        <form
          onSubmit={(e) => {
            e.preventDefault()
            add()
          }}
        >
          <Field label="Convidar pelo nome de usuário" as="div">
            <div className="flex gap-2">
              <input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="nome de usuário"
                autoComplete="off"
                aria-label="Usuário para compartilhar"
                className={`${inputCls} min-w-0 flex-1`}
              />
              <button type="submit" disabled={busy || !username.trim()} className={btnPrimary}>
                {busy ? 'Aguarde…' : 'Adicionar'}
              </button>
            </div>
          </Field>
        </form>

        <section className="flex flex-col gap-2">
          <SectionTitle className="mb-0">Regras da mesa</SectionTitle>
          <div className={card}>
            <SettingRow title="Jogo por turno" hint="Os jogadores alternam a vez a cada ação.">
              <Switch
                checked={!!sharing?.turn_mode}
                label="Jogo por turno"
                disabled={!sharing || savingTurn}
                onChange={toggleTurn}
              />
            </SettingRow>
            {sharing?.turn_mode ? (
              <p className="mt-2 text-xs font-medium text-accent-pri">
                Vez de {sharing.turn_user || '—'}
              </p>
            ) : null}
            {sharing?.turn_mode && tableOwner ? (
              <label className="mt-2 flex items-center justify-between gap-3 border-t border-subtle pt-2 text-sm text-secondary">
                <span>Passar a vez sozinho depois de</span>
                <select
                  value={table.turn_timeout_s || 0}
                  disabled={savingTable}
                  onChange={(e) => setRule({ turn_timeout_s: Number(e.target.value) })}
                  aria-label="Tempo de cada vez"
                  className={selectCls}
                >
                  {TIMER_OPTIONS.map((s) => (
                    <option key={s} value={s}>{s ? timerLabel(s) : 'nunca'}</option>
                  ))}
                </select>
              </label>
            ) : null}
          </div>

          {tableOwner && (
            <div className={card}>
              <SettingRow title="Lugares na mesa" hint={`${seatsText(table)} ocupados, contando você.`}>
                <select
                  value={table.max_seats || 5}
                  disabled={savingTable}
                  onChange={(e) => setRule({ max_seats: Number(e.target.value) })}
                  aria-label="Limite de lugares na mesa"
                  className={selectCls}
                >
                  {SEAT_OPTIONS.map((n) => (
                    <option key={n} value={n} disabled={n < (table.seats_taken || 1)}>{n} lugares</option>
                  ))}
                </select>
              </SettingRow>
              <div className="mt-3 border-t border-subtle pt-3">
                <SettingRow
                  title="Combate entre jogadores"
                  hint={table.pvp
                    ? 'Um jogador pode atacar ou roubar o personagem de outro.'
                    : 'Desligado: as regras recusam ataque e roubo contra outro jogador.'}
                >
                  <Switch
                    checked={!!table.pvp}
                    label="Combate entre jogadores"
                    disabled={savingTable}
                    onChange={() => setRule({ pvp: !table.pvp })}
                  />
                </SettingRow>
              </div>
            </div>
          )}

          <div className={card}>
            <SettingRow title="Modo mestre" hint="As ações dos jogadores esperam a sua aprovação.">
              <Switch
                checked={!!sharing?.dm_mode}
                label="Modo mestre"
                disabled={!sharing || savingDm}
                onChange={toggleDm}
              />
            </SettingRow>
          </div>
        </section>
      </div>
    </Modal>
  )
}
