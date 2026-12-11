import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Users as UsersIcon } from 'lucide-react'

import { api } from '../api.js'
import { getOpenTable, joinOpenTable, listOpenTables, setOpenTable } from '../api/community.js'
import HeroChoice from './HeroChoice.jsx'
import { joinNotice } from './heroView.js'
import Modal from './Modal.jsx'
import { useToast } from './Toast.jsx'
import { joinLabel, tableLine } from './openTablesView.js'

const inputCls = 'w-full rounded-lg border border-subtle bg-elevated px-3 py-2 text-sm text-primary outline-none focus:border-accent-pri'

// Dono abre (ou fecha) uma das suas mesas para as contas do servidor.
function OpenMine({ me, onClose, onChanged }) {
  const toast = useToast()
  const [mine, setMine] = useState(null)
  const [pick, setPick] = useState('')
  const [flag, setFlag] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.listAdventures()
      .then((list) => setMine((list || []).filter((adv) => (adv.owner || '') === me && adv.source !== 'character_studio')))
      .catch((error) => { toast(error.message); setMine([]) })
  }, [me, toast])

  useEffect(() => {
    setFlag(null)
    if (!pick) return
    getOpenTable(pick).then(setFlag).catch((error) => toast(error.message))
  }, [pick, toast])

  const save = async (open) => {
    setBusy(true)
    try {
      setFlag(await setOpenTable(pick, { open, note: flag?.note || '' }))
      toast(open ? 'Mesa aberta: ela aparece na tela inicial das outras contas.' : 'Mesa fechada para novas entradas.')
      onChanged()
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal title="Abrir uma mesa minha" onClose={onClose}>
      <div className="flex flex-col gap-3">
        <p className="text-sm text-secondary">
          Uma mesa aberta aparece na tela inicial de todas as contas deste servidor e qualquer uma pode entrar,
          sem código. Quem já entrou continua na mesa depois que você fechar.
        </p>
        {mine === null ? (
          <p className="text-sm text-muted">Carregando suas aventuras…</p>
        ) : mine.length === 0 ? (
          <p className="text-sm text-muted">Você ainda não tem aventuras.</p>
        ) : (
          <select aria-label="Aventura" value={pick} onChange={(event) => setPick(event.target.value)} className={inputCls}>
            <option value="">Escolha a aventura…</option>
            {mine.map((adv) => <option key={adv.id} value={adv.id}>{adv.title}</option>)}
          </select>
        )}
        {pick && flag && (
          <>
            <label className="flex flex-col gap-1 text-xs text-muted">
              Recado para quem chega (opcional)
              <input
                maxLength={280}
                value={flag.note}
                placeholder="Ex.: jogamos às sextas, tom de terror leve."
                onChange={(event) => setFlag({ ...flag, note: event.target.value })}
                className={inputCls}
              />
            </label>
            <div className="flex flex-wrap justify-end gap-2">
              {flag.open && (
                <button type="button" disabled={busy} onClick={() => save(false)} className="rounded-lg border border-subtle px-4 py-2 text-sm text-secondary hover:bg-elevated disabled:opacity-50">
                  Fechar a mesa
                </button>
              )}
              <button type="button" disabled={busy} onClick={() => save(true)} className="rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50">
                {flag.open ? 'Salvar recado' : 'Abrir a mesa'}
              </button>
            </div>
          </>
        )}
      </div>
    </Modal>
  )
}

// Home: mesas abertas do servidor, com a orientação para quem nunca jogou em
// grupo. Sem mesas abertas a seção encolhe para um botão discreto.
export default function OpenTables() {
  const navigate = useNavigate()
  const toast = useToast()
  const [data, setData] = useState(null)
  const [me, setMe] = useState('')
  const [joining, setJoining] = useState('')
  const [confirm, setConfirm] = useState(null)
  const [heroId, setHeroId] = useState('')
  const [openMine, setOpenMine] = useState(false)

  const load = useCallback(() => {
    listOpenTables().then(setData).catch(() => setData({ tables: [], orientation: [] }))
  }, [])

  useEffect(() => {
    load()
    api.checkAuth().then((session) => setMe(session?.user || '')).catch(() => {})
  }, [load])

  const enter = async (table) => {
    if (table.joined) {
      navigate(`/play/${table.adventure_id}`)
      return
    }
    setJoining(table.adventure_id)
    try {
      const result = await joinOpenTable(table.adventure_id, heroId)
      if (joinNotice(result)) toast(joinNotice(result), result.hero?.applied ? 'success' : undefined)
      navigate(`/play/${result.adventure_id}`)
    } catch (error) {
      toast(error.message)
      setJoining('')
    }
  }

  if (!data) return null
  return (
    <section aria-labelledby="home-open-tables" data-testid="open-tables" className="border-t border-subtle pt-6">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 id="home-open-tables" className="text-xs font-semibold uppercase tracking-wide text-muted">
          Mesas abertas
        </h2>
        <button type="button" onClick={() => setOpenMine(true)} className="rounded-full text-sm font-medium text-accent-pri hover:underline">
          Abrir uma mesa minha
        </button>
      </div>
      {data.tables.length === 0 ? (
        <p className="text-sm text-muted">Nenhuma mesa aberta agora. Abra uma das suas para jogar em grupo.</p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {data.tables.map((table) => (
            <li key={table.adventure_id} className="flex flex-col gap-2 rounded-xl border border-subtle bg-surface p-4">
              <div className="flex items-start gap-2">
                <UsersIcon className="mt-0.5 h-4 w-4 shrink-0 text-accent-pri" aria-hidden="true" />
                <div className="min-w-0">
                  <div className="truncate font-semibold text-primary">{table.title}</div>
                  <div className="text-xs text-muted">{tableLine(table)}</div>
                </div>
              </div>
              {table.description && <p className="line-clamp-2 text-sm text-secondary">{table.description}</p>}
              {table.note && <p className="text-sm italic text-secondary">“{table.note}”</p>}
              <button
                type="button"
                disabled={joining === table.adventure_id}
                onClick={() => (table.joined ? enter(table) : setConfirm(table))}
                className="mt-auto self-start rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
              >
                {joinLabel(table, joining === table.adventure_id)}
              </button>
            </li>
          ))}
        </ul>
      )}
      {confirm && (
        <Modal title={`Entrar em «${confirm.title}»`} onClose={() => setConfirm(null)}>
          <div className="flex flex-col gap-3">
            <p className="text-sm text-secondary">Antes de entrar, o combinado da mesa:</p>
            <ul className="list-disc space-y-1 pl-5 text-sm text-primary">
              {data.orientation.map((line) => <li key={line}>{line}</li>)}
            </ul>
            <HeroChoice value={heroId} onChange={setHeroId} disabled={Boolean(joining)} />
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setConfirm(null)} className="rounded-lg border border-subtle px-4 py-2 text-sm text-secondary hover:bg-elevated">
                Agora não
              </button>
              <button
                type="button"
                disabled={Boolean(joining)}
                onClick={() => enter(confirm)}
                className="rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
              >
                {joinLabel(confirm, Boolean(joining))}
              </button>
            </div>
          </div>
        </Modal>
      )}
      {openMine && <OpenMine me={me} onClose={() => setOpenMine(false)} onChanged={load} />}
    </section>
  )
}
