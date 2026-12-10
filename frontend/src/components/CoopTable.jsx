import { useCallback, useEffect, useRef, useState } from 'react'
import * as coopApi from '../api/coop.js'
import {
  clientIdFor, lastChatId, mergeChat, newClientId, policyLabel, roundSummary,
  seatLabel, seatRows,
} from './coopTable.js'

const HEARTBEAT_MS = 15000

const isView = (v) => v && typeof v === 'object' && 'enabled' in v && 'me' in v

/** Estado da mesa cooperativa de uma aventura. O GET periódico também serve de
 * batimento de presença. Falhas de rede são engolidas: o painel só não muda. */
export function useCoopTable(adventureId, { enabled = true } = {}) {
  const [view, setView] = useState(null)
  const [chat, setChat] = useState([])
  const [error, setError] = useState('')
  const idRef = useRef(adventureId)
  const chatRef = useRef([])
  const pendingIntent = useRef(null)
  const pendingChat = useRef(null)
  idRef.current = adventureId
  const active = Boolean(view?.enabled)

  // Troca de aventura: começa do zero.
  useEffect(() => {
    setView(null)
    setChat([])
    setError('')
    chatRef.current = []
    pendingIntent.current = null
    pendingChat.current = null
  }, [adventureId])

  const accept = useCallback((id, next) => {
    if (id !== idRef.current || !isView(next)) return null
    setView(next)
    return next
  }, [])

  const refresh = useCallback(async () => {
    const id = idRef.current
    if (!id) return null
    try {
      return accept(id, await coopApi.getCoop(id))
    } catch {
      return null
    }
  }, [accept])

  const pullChat = useCallback(async () => {
    const id = idRef.current
    if (!id) return
    try {
      const res = await coopApi.listChat(id, lastChatId(chatRef.current))
      if (id !== idRef.current) return
      const merged = mergeChat(chatRef.current, res?.messages)
      if (merged.length !== chatRef.current.length) {
        chatRef.current = merged
        setChat(merged)
      }
    } catch { /* silencioso */ }
  }, [])

  useEffect(() => {
    if (!enabled || !adventureId) return undefined
    let alive = true
    let polling = false
    let dirty = false
    const tick = async () => {
      if (!alive || document.hidden) return
      if (polling) { dirty = true; return }
      polling = true
      do {
        dirty = false
        const next = await refresh()
        if (alive && next?.enabled) await pullChat()
      } while (alive && dirty)
      polling = false
    }
    const onSync = event => { if (event.detail === adventureId) tick() }
    tick()
    window.addEventListener('aidl:coop-sync', onSync)
    document.addEventListener('visibilitychange', tick)
    const timer = active ? setInterval(tick, HEARTBEAT_MS) : null
    return () => {
      alive = false
      clearInterval(timer)
      window.removeEventListener('aidl:coop-sync', onSync)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [enabled, adventureId, active, refresh, pullChat])

  // Executa uma mutação, adota a view devolvida (ou relê) e repassa o erro.
  const mutate = useCallback(async (fn, pick = (r) => r) => {
    const id = idRef.current
    if (!id) return null
    setError('')
    try {
      const res = await fn(id)
      return accept(id, pick(res)) || await refresh()
    } catch (e) {
      if (id === idRef.current) setError(e?.message || 'Falha na mesa.')
      throw e
    }
  }, [accept, refresh])

  const submit = useCallback(async (type, text) => {
    const { pending, clientId } = clientIdFor(pendingIntent.current, type, text)
    pendingIntent.current = pending
    try {
      const next = await mutate(
        (id) => coopApi.putIntent(id, { type, text: String(text || '').trim(), client_id: clientId }),
        (r) => r?.coop,
      )
      pendingIntent.current = null
      return next
    } catch (e) {
      // Só falha de rede mantém o id: o mesmo texto reenviado é deduplicado.
      if (e?.status !== 0) pendingIntent.current = null
      throw e
    }
  }, [mutate])

  const withdraw = useCallback(() => mutate((id) => coopApi.withdrawIntent(id)), [mutate])
  const setConfig = useCallback((cfg) => mutate((id) => coopApi.setCoop(id, cfg)), [mutate])
  const mark = useCallback((username, body) =>
    mutate((id) => coopApi.markPlayer(id, username, body)), [mutate])
  const setNote = useCallback((note) => mutate((id) => coopApi.putNote(id, note)), [mutate])

  const createInvite = useCallback(async () => {
    const id = idRef.current
    setError('')
    try {
      const invite = await coopApi.createInvite(id)
      refresh()
      return invite
    } catch (e) {
      setError(e?.message || 'Falha ao criar convite.')
      throw e
    }
  }, [refresh])

  const revokeInvite = useCallback(async (code) => {
    const id = idRef.current
    setError('')
    try {
      await coopApi.revokeInvite(id, code)
    } catch (e) {
      setError(e?.message || 'Falha ao revogar convite.')
    }
    return refresh()
  }, [refresh])

  const sendChat = useCallback(async (text) => {
    const id = idRef.current
    const body = String(text || '').trim()
    if (!id || !body) return null
    if (pendingChat.current?.text !== body) pendingChat.current = { text: body, clientId: newClientId() }
    setError('')
    try {
      const res = await coopApi.postChat(id, { text: body, client_id: pendingChat.current.clientId })
      pendingChat.current = null
      if (id === idRef.current && res?.message) {
        chatRef.current = mergeChat(chatRef.current, [res.message])
        setChat(chatRef.current)
      }
      return res?.message || null
    } catch (e) {
      if (e?.status !== 0) pendingChat.current = null
      if (id === idRef.current) setError(e?.message || 'Mensagem não enviada.')
      throw e
    }
  }, [])

  return {
    view, active: !!view?.enabled, chat, error, clearError: () => setError(''),
    refresh, submit, withdraw, sendChat, setConfig, mark, setNote, createInvite, revokeInvite,
  }
}

const btn = 'inline-flex min-h-9 items-center rounded-md border border-subtle px-2.5 py-1 text-xs text-secondary transition hover:text-primary disabled:cursor-not-allowed disabled:opacity-40'
const btnPri = 'inline-flex min-h-9 items-center rounded-md bg-accent-pri px-3 py-1 text-xs font-semibold text-canvas transition hover:bg-accent-hov disabled:cursor-not-allowed disabled:opacity-40'
const label = 'text-[10px] font-semibold uppercase tracking-wider text-muted'

function quiet(promise) {
  Promise.resolve(promise).catch(() => {})
}

function Invites({ coop }) {
  const invites = coop.view?.invites || []
  const [copied, setCopied] = useState('')
  const copy = async (code) => {
    try {
      await navigator.clipboard?.writeText(`${window.location.origin}/entrar/${code}`)
      setCopied(code)
      setTimeout(() => setCopied(''), 1500)
    } catch { /* sem área de transferência: o código está visível */ }
  }
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
      {invites.length === 0 && <span className="text-muted">Nenhum convite ativo.</span>}
      {invites.map((inv) => (
        <span key={inv.code} className="inline-flex items-center gap-1 rounded-md border border-subtle bg-elevated px-2 py-1">
          <code className="select-all font-mono text-sm tracking-widest text-primary">{inv.code}</code>
          <button type="button" className="px-1 text-muted hover:text-primary" onClick={() => copy(inv.code)}
            aria-label={`Copiar código ${inv.code}`}>
            {copied === inv.code ? 'link copiado' : 'copiar link'}
          </button>
          <button type="button" className="px-1 text-muted hover:text-red-400"
            onClick={() => quiet(coop.revokeInvite(inv.code))} aria-label={`Revogar código ${inv.code}`}>
            revogar
          </button>
        </span>
      ))}
      <button type="button" className={btn} onClick={() => quiet(coop.createInvite())}>Gerar código</button>
      <span className="w-full text-[11px] text-muted">Quem tem conta neste servidor entra pelo código.</span>
    </div>
  )
}

function Chat({ coop }) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [seen, setSeen] = useState(0)
  const listRef = useRef(null)
  const me = coop.view?.me?.username
  const messages = coop.chat || []
  const last = lastChatId(messages)
  const unread = open ? 0 : messages.filter((m) => m.id > seen && m.username !== me).length

  useEffect(() => {
    if (!open) return
    setSeen(last)
    const el = listRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [open, last])

  const send = async () => {
    const text = draft.trim()
    if (!text || sending) return
    setSending(true)
    try {
      await coop.sendChat(text)
      setDraft('')
    } catch { /* erro aparece no painel; texto fica para reenviar */ } finally {
      setSending(false)
    }
  }

  return (
    <div className="mt-2">
      <button type="button" className="text-xs text-secondary hover:text-primary" aria-expanded={open}
        onClick={() => setOpen((v) => !v)}>
        {open ? '▾' : '▸'} Chat da mesa
        <span className="text-muted"> (fora da história, não gasta turno)</span>
        {unread > 0 && (
          <span className="ml-1 rounded-full bg-accent-pri px-1.5 text-[10px] font-bold text-canvas">{unread}</span>
        )}
      </button>
      {open && (
        <div className="mt-1 rounded-lg border border-subtle bg-elevated">
          <ul ref={listRef} className="max-h-40 overflow-y-auto px-3 py-2 text-sm" aria-live="polite">
            {messages.length === 0 && <li className="text-xs text-muted">Nenhuma mensagem ainda.</li>}
            {messages.map((m) => (
              <li key={m.id} className="break-words">
                <span className={`text-xs font-semibold ${m.username === me ? 'text-accent-pri' : 'text-secondary'}`}>
                  {m.username}:
                </span>{' '}
                <span className="text-primary">{m.text}</span>
              </li>
            ))}
          </ul>
          <div className="flex gap-1 border-t border-subtle p-1.5">
            <input
              type="text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent?.isComposing) {
                  e.preventDefault()
                  send()
                }
              }}
              maxLength={500}
              placeholder="Mensagem para a mesa…"
              aria-label="Mensagem do chat da mesa"
              className="min-h-9 min-w-0 flex-1 rounded-md bg-transparent px-2 text-sm text-primary outline-none placeholder:text-muted"
            />
            <button type="button" className={btn} disabled={!draft.trim() || sending} onClick={send}>Enviar</button>
          </div>
        </div>
      )}
    </div>
  )
}

function GmTools({ coop, round, busy }) {
  const [note, setNote] = useState(round.gm_note || '')
  const focused = useRef(false)
  const open = round.status === 'open'
  useEffect(() => {
    if (!focused.current) setNote(round.gm_note || '')
  }, [round.gm_note, round.id])

  const giveBack = (intent) => {
    const reply = window.prompt(`Recado para ${intent.username} (por que a ação voltou):`, '')
    if (reply === null) return
    quiet(coop.mark(intent.username, { status: 'returned', reply }))
  }

  return (
    <details className="mt-2 rounded-lg border border-subtle bg-elevated px-3 py-2">
      <summary className="cursor-pointer text-xs text-secondary">Ferramentas do mestre</summary>
      <div className="mt-2 flex flex-col gap-2">
        {(round.intents || []).length > 0 && <div className={label}>Ações prontas</div>}
        {(round.intents || []).map((it) => (
          <div key={it.username} className="flex items-start justify-between gap-2">
            <p className="min-w-0 break-words text-sm text-primary">
              <span className="text-[10px] font-bold uppercase text-accent-pri">{it.username} · {it.type}</span>{' '}
              {it.text}
            </p>
            <button type="button" className={btn} disabled={!open || busy} onClick={() => giveBack(it)}>Devolver</button>
          </div>
        ))}
        {(round.waiting || []).map((s) => (
          <div key={s.username} className="flex items-center justify-between gap-2 text-sm">
            <span className="text-secondary">{s.character} aguardando</span>
            <button type="button" className={btn} disabled={!open || busy}
              onClick={() => quiet(coop.mark(s.username, { status: 'absent' }))}>Marcar ausente</button>
          </div>
        ))}
        {(round.absent || []).map((s) => (
          <div key={s.username} className="flex items-center justify-between gap-2 text-sm">
            <span className="text-secondary">{s.character} ausente</span>
            <button type="button" className={btn} disabled={!open || busy}
              onClick={() => quiet(coop.mark(s.username, { status: 'present' }))}>Voltou</button>
          </div>
        ))}
        <label className="flex flex-col gap-1">
          <span className={label}>Nota do mestre</span>
          <textarea
            value={note}
            rows={2}
            maxLength={1000}
            disabled={!open}
            onFocus={() => { focused.current = true }}
            onChange={(e) => setNote(e.target.value)}
            onBlur={() => {
              focused.current = false
              if (note.trim() !== (round.gm_note || '').trim()) quiet(coop.setNote(note))
            }}
            placeholder="Entra na narração desta rodada (só você vê)."
            className="w-full resize-none rounded-md border border-subtle bg-transparent px-2 py-1 text-sm text-primary outline-none placeholder:text-muted"
          />
        </label>
        <div>
          <button type="button" className={btn} disabled={!open || busy}
            onClick={() => quiet(coop.setConfig({ enabled: false }))}>Desligar rodada</button>
        </div>
      </div>
    </details>
  )
}

function MyIntent({ coop, view, round, busy }) {
  const mine = round.my_intent
  const open = round.status === 'open'
  if (mine?.status === 'ready') {
    return (
      <div className="flex items-start justify-between gap-2 rounded-lg border border-emerald-700/40 bg-emerald-700/10 px-3 py-1.5">
        <p className="min-w-0 break-words text-sm text-primary">
          <span className="text-xs font-semibold text-emerald-400">Pronto:</span> {mine.text}
        </p>
        {open && (
          <button type="button" className={btn} disabled={busy} onClick={() => quiet(coop.withdraw())}>Desfazer</button>
        )}
      </div>
    )
  }
  if (mine?.status === 'returned') {
    return (
      <p className="rounded-lg border border-warn-300/40 px-3 py-1.5 text-sm text-warn-300/90">
        O mestre devolveu sua ação{mine.gm_reply ? `: “${mine.gm_reply}”` : '.'} Reescreva e envie de novo.
      </p>
    )
  }
  if (mine?.status === 'absent') {
    return <p className="text-xs text-muted">Você está como ausente nesta rodada; enviar uma ação te traz de volta.</p>
  }
  if (!view.me?.has_character) {
    return view.me?.is_gm ? null : <p className="text-xs text-muted">Crie seu personagem para jogar a rodada.</p>
  }
  return open
    ? <p className="text-xs text-muted">Escreva sua ação abaixo; ela espera os outros e a rodada é narrada de uma vez.</p>
    : null
}

/** Painel compacto acima da barra de entrada. `coop` é o retorno de useCoopTable. */
export function CoopPanel({ coop, busy = false, onResolve }) {
  const [showInvites, setShowInvites] = useState(false)
  const view = coop?.view
  if (!view) return null
  const owner = !!view.me?.is_owner
  const err = coop.error ? (
    <p role="alert" className="mt-1 text-xs text-red-400">
      {coop.error}{' '}
      <button type="button" className="underline" onClick={coop.clearError}>ok</button>
    </p>
  ) : null

  if (!view.enabled) {
    if (!owner) return null
    return (
      <section aria-label="Mesa cooperativa" className="border-t border-subtle bg-surface/95 px-4 py-1.5">
        <div className="mx-auto w-full max-w-4xl 2xl:max-w-5xl">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className={label}>Mesa</span>
            <button type="button" className={btn} disabled={busy}
              onClick={() => quiet(coop.setConfig({ enabled: true }))}>Ativar rodada simultânea</button>
            <button type="button" className={btn} aria-expanded={showInvites}
              onClick={() => setShowInvites((v) => !v)}>Convite</button>
          </div>
          {showInvites && <Invites coop={coop} />}
          {err}
        </div>
      </section>
    )
  }

  const round = view.round || {}
  const resolving = round.status === 'resolving'
  const rows = seatRows(round)

  return (
    <section aria-label="Rodada simultânea" className="border-t border-subtle bg-surface/95 px-4 py-2">
      <div className="mx-auto flex w-full max-w-4xl flex-col gap-1.5 2xl:max-w-5xl">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className={label}>Rodada {round.number || 1}</span>
          <span className="text-xs text-secondary" aria-live="polite">{roundSummary(round)}</span>
          {owner && (
            <div className="ml-auto flex items-center gap-1" role="group" aria-label="Política de ausência">
              {['wait', 'present'].map((p) => (
                <button key={p} type="button" aria-pressed={view.absence_policy === p}
                  disabled={view.absence_policy === p}
                  onClick={() => quiet(coop.setConfig({ absence_policy: p }))}
                  className={`min-h-8 rounded-full border px-2 text-[11px] transition ${view.absence_policy === p
                    ? 'border-accent-pri/50 bg-accent-pri/15 text-accent-pri'
                    : 'border-subtle text-muted hover:text-primary'}`}>
                  {policyLabel(p)}
                </button>
              ))}
              <button type="button" className="min-h-8 rounded-full border border-subtle px-2 text-[11px] text-muted hover:text-primary"
                aria-expanded={showInvites} onClick={() => setShowInvites((v) => !v)}>Convite</button>
            </div>
          )}
        </div>

        {rows.length > 0 && (
          <ul className="flex flex-wrap gap-1.5" aria-label="Prontidão dos jogadores">
            {rows.map((r) => (
              <li key={r.username}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs ${r.state === 'ready'
                  ? 'border-emerald-700/50 text-emerald-400'
                  : r.state === 'absent' ? 'border-subtle text-muted line-through' : 'border-subtle text-secondary'}`}>
                <span aria-label={r.present ? 'online' : 'offline'} title={r.present ? 'online' : 'offline'}
                  className={`h-1.5 w-1.5 rounded-full ${r.present ? 'bg-emerald-500' : 'bg-zinc-500'}`} />
                <span className="max-w-[9rem] truncate">{r.character || r.username}</span>
                <span className="text-[10px] opacity-80">{seatLabel(r)}</span>
              </li>
            ))}
          </ul>
        )}

        {view.policy_text && <p className="text-[11px] text-muted">{view.policy_text}</p>}
        {showInvites && owner && <Invites coop={coop} />}

        {resolving ? (
          <p className="text-sm text-accent-pri" aria-live="polite">Narrando a rodada…</p>
        ) : (
          <>
            <MyIntent coop={coop} view={view} round={round} busy={busy} />
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className={btnPri} disabled={!round.can_resolve || busy}
                onClick={() => onResolve?.(round.id)}>Resolver rodada</button>
              {!round.can_resolve && round.blocked_reason && (
                <span className="text-xs text-muted">{round.blocked_reason}</span>
              )}
            </div>
          </>
        )}

        {owner && <GmTools coop={coop} round={round} busy={busy} />}
        <Chat coop={coop} />
        {err}
      </div>
    </section>
  )
}

export default CoopPanel
