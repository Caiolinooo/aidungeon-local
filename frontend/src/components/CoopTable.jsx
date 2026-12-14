import { useCallback, useEffect, useRef, useState } from 'react'
import * as coopApi from '../api/coop.js'
import { confirmDialog, promptDialog } from './askDialog.js'
import {
  GM_TIMEOUT_OPTIONS, TIMER_OPTIONS, chatAuthor, clientIdFor, clockText, gmTimeoutLabel, lastChatId,
  loadSeen, mergeChat, myNames, newClientId, policyLabel, replySnippet, roundSummary, saveSeen,
  seatLabel, seatRows, secondsLeft, shouldSendTyping, showsGmTimeout, splitMentions, tableNames,
  timerChipText, timerChipTitle, timerLabel, timerResolveDelay, typingNow, typingText, unreadCount,
} from './coopTable.js'
import { useNotifyPreference } from '../hooks/useTableNotifications.js'

const HEARTBEAT_MS = 15000

const isView = (v) => v && typeof v === 'object' && 'enabled' in v && 'me' in v

/** Estado da mesa de uma aventura: rodada, chat, vez e avisos. O GET periódico
 * também serve de batimento de presença, por isso só roda com a aba à vista; com
 * a aba oculta, a mesa só relê quando o servidor avisa (leitura passiva, que não
 * conta presença). Falhas de rede são engolidas: o painel só não muda.
 * `turnUser`: de quem é a vez (modo turno); trocar relê a mesa na hora. */
export function useCoopTable(adventureId, { enabled = true, turnUser = '' } = {}) {
  const [view, setView] = useState(null)
  const [stamp, setStamp] = useState(0)
  const [chat, setChat] = useState([])
  const [error, setError] = useState('')
  const [chatOpen, setChatOpen] = useState(false)
  const [seen, setSeen] = useState(0)
  const [typing, setTyping] = useState({})
  const idRef = useRef(adventureId)
  const chatRef = useRef([])
  const revRef = useRef(null)
  const pendingIntent = useRef(null)
  const pendingChat = useRef(null)
  const typedAt = useRef(0)
  idRef.current = adventureId
  const active = Boolean(view?.enabled)
  const shared = Boolean(view?.shared)
  const live = active || shared
  const me = view?.me?.username || ''

  // Troca de aventura: começa do zero.
  useEffect(() => {
    setView(null)
    setChat([])
    setError('')
    setChatOpen(false)
    setTyping({})
    chatRef.current = []
    revRef.current = null
    pendingIntent.current = null
    pendingChat.current = null
  }, [adventureId])

  useEffect(() => {
    if (adventureId && me) setSeen(loadSeen(adventureId, me))
  }, [adventureId, me])

  const accept = useCallback((id, next) => {
    if (id !== idRef.current || !isView(next)) return null
    setView(next)
    setStamp(Date.now())
    return next
  }, [])

  const refresh = useCallback(async ({ passive = false } = {}) => {
    const id = idRef.current
    if (!id) return null
    try {
      return accept(id, await coopApi.getCoop(id, { passive }))
    } catch {
      return null
    }
  }, [accept])

  // Mensagens novas chegam por `after`; edição e exclusão mudam mensagens
  // antigas, então o servidor sobe `chat_rev` e a lista inteira é relida.
  const pullChat = useCallback(async ({ passive = false, rev = null } = {}) => {
    const id = idRef.current
    if (!id) return
    const reload = rev != null && revRef.current != null && rev !== revRef.current
    try {
      const res = await coopApi.listChat(id, reload ? 0 : lastChatId(chatRef.current), { passive })
      if (id !== idRef.current) return
      if (res?.chat_rev != null) revRef.current = res.chat_rev
      const merged = reload ? mergeChat([], res?.messages) : mergeChat(chatRef.current, res?.messages)
      if (reload || merged.length !== chatRef.current.length) {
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
    const tick = async (fromServer = false) => {
      if (!alive) return
      const hidden = document.hidden
      if (hidden && !fromServer) return
      if (polling) { dirty = true; return }
      polling = true
      do {
        dirty = false
        const next = await refresh({ passive: hidden })
        if (alive && (next?.enabled || next?.shared)) await pullChat({ passive: hidden, rev: next.chat_rev })
      } while (alive && dirty)
      polling = false
    }
    const onSync = (event) => { if (event.detail === adventureId) tick(true) }
    const onVisible = () => tick(false)
    const beat = () => tick(false)
    tick(false)
    window.addEventListener('aidl:coop-sync', onSync)
    document.addEventListener('visibilitychange', onVisible)
    const timer = live ? setInterval(beat, HEARTBEAT_MS) : null
    return () => {
      alive = false
      clearInterval(timer)
      window.removeEventListener('aidl:coop-sync', onSync)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [enabled, adventureId, live, turnUser, refresh, pullChat])

  // "Fulano está escrevendo…": chega pelo canal de eventos e some sozinho.
  useEffect(() => {
    const onTyping = (event) => {
      const { id, user } = event.detail || {}
      if (id !== idRef.current || !user) return
      setTyping((prev) => ({ ...prev, [user]: Date.now() }))
    }
    window.addEventListener('aidl:coop-typing', onTyping)
    return () => window.removeEventListener('aidl:coop-typing', onTyping)
  }, [])
  const typingUsers = typingNow(typing, me)
  const someoneTyping = typingUsers.length > 0
  useEffect(() => {
    if (!someoneTyping) return undefined
    const timer = setInterval(() => setTyping((prev) => ({ ...prev })), 1000)
    return () => clearInterval(timer)
  }, [someoneTyping])

  const notifyTyping = useCallback(() => {
    const id = idRef.current
    if (!id || !shouldSendTyping(typedAt.current)) return
    typedAt.current = Date.now()
    coopApi.sendTyping(id).catch(() => {})
  }, [])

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
  const pauseTimer = useCallback((paused) => mutate((id) => coopApi.pauseTimer(id, paused)), [mutate])
  const skipTurn = useCallback(() => mutate((id) => coopApi.skipTurn(id), (r) => r?.coop), [mutate])
  const speakAsNpc = useCallback((npcId, text) =>
    mutate((id) => coopApi.speakAsNpc(id, npcId, text), (r) => r?.coop), [mutate])
  const removeNpcLine = useCallback((index) =>
    mutate((id) => coopApi.removeNpcLine(id, index)), [mutate])
  const retire = useCallback(() => mutate((id) => coopApi.retireCharacter(id), () => null), [mutate])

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

  const adopt = useCallback((id, message) => {
    if (id !== idRef.current || !message) return
    chatRef.current = mergeChat(chatRef.current, [message])
    setChat(chatRef.current)
  }, [])

  const sendChat = useCallback(async (text, { toUser = '', replyTo = null } = {}) => {
    const id = idRef.current
    const body = String(text || '').trim()
    if (!id || !body) return null
    const key = `${toUser}\u0000${replyTo || ''}\u0000${body}`
    if (pendingChat.current?.key !== key) pendingChat.current = { key, clientId: newClientId() }
    setError('')
    try {
      const res = await coopApi.postChat(id, {
        text: body, client_id: pendingChat.current.clientId, to_user: toUser, reply_to: replyTo,
      })
      pendingChat.current = null
      adopt(id, res?.message)
      return res?.message || null
    } catch (e) {
      if (e?.status !== 0) pendingChat.current = null
      if (id === idRef.current) setError(e?.message || 'Mensagem não enviada.')
      throw e
    }
  }, [adopt])

  const changeChat = useCallback(async (call, fallback) => {
    const id = idRef.current
    if (!id) return null
    setError('')
    try {
      const res = await call(id)
      adopt(id, res?.message)
      return res?.message || null
    } catch (e) {
      if (id === idRef.current) setError(e?.message || fallback)
      throw e
    }
  }, [adopt])
  const editChat = useCallback((messageId, text) => changeChat(
    (id) => coopApi.editChat(id, messageId, String(text || '').trim()), 'Mensagem não editada.',
  ), [changeChat])
  const deleteChat = useCallback((messageId) => changeChat(
    (id) => coopApi.deleteChat(id, messageId), 'Mensagem não apagada.',
  ), [changeChat])

  // Chat aberto = tudo lido; o último id visto fica guardado por jogador.
  const last = lastChatId(chat)
  useEffect(() => {
    if (!chatOpen || !adventureId || !me || last <= seen) return
    setSeen(last)
    saveSeen(adventureId, me, last)
  }, [chatOpen, adventureId, me, last, seen])

  const openChat = useCallback(() => setChatOpen(true), [])
  const toggleChat = useCallback(() => setChatOpen((v) => !v), [])

  return {
    view, stamp, active, shared, chat, error, clearError: () => setError(''),
    chatOpen, openChat, toggleChat, setChatOpen,
    chatUnread: chatOpen ? 0 : unreadCount(chat, seen, me),
    typingUsers, notifyTyping,
    refresh, submit, withdraw, sendChat, editChat, deleteChat, setConfig, mark, setNote, pauseTimer,
    createInvite, revokeInvite, skipTurn, speakAsNpc, removeNpcLine, retire,
  }
}

/** Segundos que faltam numa contagem do servidor, atualizados duas vezes por segundo. */
function useCountdown(remaining, stamp) {
  const [, force] = useState(0)
  const running = remaining != null
  useEffect(() => {
    if (!running) return undefined
    const timer = setInterval(() => force((n) => n + 1), 500)
    return () => clearInterval(timer)
  }, [running, stamp])
  return running ? secondsLeft(remaining, stamp) : null
}

const btn = 'inline-flex min-h-9 items-center rounded-md border border-subtle px-2.5 py-1 text-xs text-secondary transition hover:text-primary disabled:cursor-not-allowed disabled:opacity-40'
const btnPri = 'inline-flex min-h-9 items-center rounded-md bg-accent-pri px-3 py-1 text-xs font-semibold text-canvas transition hover:bg-accent-hov disabled:cursor-not-allowed disabled:opacity-40'
const label = 'text-[10px] font-semibold uppercase tracking-wider text-muted'
const link = 'px-1 py-1 text-[11px] text-muted underline-offset-2 hover:text-primary hover:underline'
const field = 'min-h-9 min-w-0 rounded-md border border-subtle bg-transparent px-2 text-sm text-primary outline-none placeholder:text-muted focus:border-accent-pri/60'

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
      <span className="w-full text-[11px] text-muted">
        Quem tem conta neste servidor entra pelo código. Quem abrir o link sem estar logado entra depois do login.
      </span>
    </div>
  )
}

function ChatLine({ m, coop, names, mine, onReply, onEdit }) {
  const view = coop.view
  const me = view?.me?.username
  const own = m.username === me
  if (m.kind === 'system') {
    return <li className="py-0.5 text-center text-[11px] italic text-muted">{m.text}</li>
  }
  const quoted = replySnippet(coop.chat, m.reply_to)
  const whisper = m.to_user ? (own ? `sussurro para ${m.to_user}` : 'sussurro para você') : ''
  return (
    <li className={`break-words py-0.5 ${m.to_user ? 'rounded bg-info/10 px-1.5' : ''}`}>
      {quoted && (
        <div className="truncate border-l-2 border-subtle pl-1.5 text-[11px] text-muted">
          ↩ {quoted.author ? `${quoted.author}: ` : ''}{quoted.text}
        </div>
      )}
      <span className={`text-xs font-semibold ${own ? 'text-accent-pri' : 'text-secondary'}`}>
        {chatAuthor(m, view)}:
      </span>{' '}
      {whisper && <span className="text-[10px] font-semibold uppercase tracking-wide text-info">{whisper} · </span>}
      {m.deleted ? (
        <span className="text-xs italic text-muted">mensagem apagada</span>
      ) : (
        <span className="text-primary">
          {splitMentions(m.text, names, mine).map((part, i) => (part.mention ? (
            <span key={i} className={part.me
              ? 'rounded bg-accent-pri/20 px-0.5 font-semibold text-accent-pri'
              : 'font-semibold text-info'}>{part.text}</span>
          ) : <span key={i}>{part.text}</span>))}
        </span>
      )}
      {m.edited && <span className="ml-1 text-[10px] italic text-muted">(editada)</span>}
      {!m.deleted && (
        <span className="ml-1 whitespace-nowrap">
          <button type="button" className={link} onClick={() => onReply(m)}>responder</button>
          {own && <button type="button" className={link} onClick={() => onEdit(m)}>editar</button>}
          {own && (
            <button type="button" className={`${link} hover:text-red-400`}
              onClick={async () => {
                const yes = await confirmDialog('Apagar esta mensagem para toda a mesa?', { title: 'Apagar mensagem', confirmLabel: 'Apagar', danger: true })
                if (yes) quiet(coop.deleteChat(m.id))
              }}>
              apagar
            </button>
          )}
        </span>
      )}
    </li>
  )
}

function Chat({ coop }) {
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [toUser, setToUser] = useState('')
  const [replyTo, setReplyTo] = useState(null)
  const [editing, setEditing] = useState(null)
  const listRef = useRef(null)
  const inputRef = useRef(null)
  const view = coop.view
  const me = view?.me?.username
  const open = coop.chatOpen
  const messages = coop.chat || []
  const last = lastChatId(messages)
  const names = tableNames(view)
  const mine = myNames(view)
  const others = (view?.participants || []).filter((name) => name !== me)
  const notify = useNotifyPreference(me)

  useEffect(() => {
    if (!open) return
    const el = listRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [open, last])
  useEffect(() => {
    if (!open) return
    inputRef.current?.focus({ preventScroll: true })
    inputRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [open])
  useEffect(() => {
    if (toUser && !others.includes(toUser)) setToUser('')
  }, [toUser, others.join('\u0000')]) // eslint-disable-line react-hooks/exhaustive-deps

  const cancel = () => {
    setEditing(null)
    setReplyTo(null)
    setDraft('')
  }

  const send = async () => {
    const text = draft.trim()
    if (!text || sending) return
    setSending(true)
    try {
      if (editing) await coop.editChat(editing.id, text)
      else await coop.sendChat(text, { toUser, replyTo: replyTo?.id || null })
      cancel()
    } catch { /* erro aparece no painel; texto fica para reenviar */ } finally {
      setSending(false)
    }
  }

  const typingLine = typingText(coop.typingUsers)

  return (
    <div className="mt-1">
      <button type="button" className="inline-flex min-h-9 items-center text-xs text-secondary hover:text-primary"
        aria-expanded={open} onClick={coop.toggleChat}>
        {open ? '▾' : '▸'} Chat da mesa
        <span className="ml-1 text-muted">(fora da história, não gasta turno)</span>
        {coop.chatUnread > 0 && (
          <span className="ml-1 rounded-full bg-accent-pri px-1.5 text-[10px] font-bold text-canvas"
            aria-label={`${coop.chatUnread} mensagens não lidas`}>
            {coop.chatUnread > 99 ? '99+' : coop.chatUnread}
          </span>
        )}
      </button>
      {!open && typingLine && <span className="ml-2 text-[11px] italic text-muted">{typingLine}</span>}
      {open && (
        <div className="mt-1 rounded-lg border border-subtle bg-elevated">
          <ul ref={listRef} className="max-h-44 overflow-y-auto px-3 py-2 text-sm" aria-live="polite">
            {messages.length === 0 && <li className="text-xs text-muted">Nenhuma mensagem ainda.</li>}
            {messages.map((m) => (
              <ChatLine key={m.id} m={m} coop={coop} names={names} mine={mine}
                onReply={(msg) => { setEditing(null); setReplyTo(msg); inputRef.current?.focus() }}
                onEdit={(msg) => { setReplyTo(null); setEditing(msg); setDraft(msg.text); inputRef.current?.focus() }} />
            ))}
          </ul>
          <p className="min-h-4 px-3 text-[11px] italic text-muted" aria-live="polite">{typingLine}</p>
          {(editing || replyTo) && (
            <div className="flex items-center justify-between gap-2 border-t border-subtle px-3 py-1 text-[11px] text-muted">
              <span className="min-w-0 truncate">
                {editing ? 'Editando sua mensagem' : `Respondendo a ${replyTo.username}: ${replySnippet(messages, replyTo.id)?.text || ''}`}
              </span>
              <button type="button" className={link} onClick={cancel}>cancelar</button>
            </div>
          )}
          <div className="flex flex-wrap gap-1 border-t border-subtle p-1.5">
            {others.length > 0 && !editing && (
              <select value={toUser} onChange={(e) => setToUser(e.target.value)}
                aria-label="Para quem vai a mensagem"
                className={`${field} max-w-[8.5rem] text-xs`}>
                <option value="">Para a mesa</option>
                {others.map((name) => <option key={name} value={name}>Sussurrar: {name}</option>)}
              </select>
            )}
            <input
              ref={inputRef}
              type="text"
              value={draft}
              onChange={(e) => { setDraft(e.target.value); if (e.target.value.trim() && !toUser) coop.notifyTyping() }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent?.isComposing) {
                  e.preventDefault()
                  send()
                } else if (e.key === 'Escape' && (editing || replyTo)) {
                  cancel()
                }
              }}
              maxLength={500}
              placeholder={toUser ? `Sussurro para ${toUser}…` : 'Mensagem para a mesa… use @nome para chamar alguém'}
              aria-label="Mensagem do chat da mesa"
              className="min-h-9 min-w-[8rem] flex-1 rounded-md bg-transparent px-2 text-sm text-primary outline-none placeholder:text-muted"
            />
            <button type="button" className={btn} disabled={!draft.trim() || sending} onClick={send}>
              {editing ? 'Salvar' : 'Enviar'}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-x-2 border-t border-subtle px-3 py-1 text-[11px] text-muted">
            <button type="button" role="switch" aria-checked={notify.on} className={link}
              onClick={notify.toggle}>
              {notify.on ? '🔔 Avisos do navegador ligados' : '🔕 Avisar quando a aba estiver oculta'}
            </button>
            {notify.blocked && <span>O navegador bloqueou os avisos; a contagem aparece no título da aba.</span>}
          </div>
        </div>
      )}
    </div>
  )
}

/** Mestre fala como NPC: escolhe quem está na cena e escreve a fala. */
function NpcSpeak({ coop, busy, inRound }) {
  const cast = coop.view?.cast || []
  const [npc, setNpc] = useState('')
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const chosen = cast.some((c) => c.id === npc) ? npc : (cast[0]?.id || '')
  if (cast.length === 0) {
    return <p className="text-[11px] text-muted">Falar como NPC: nenhum NPC com ficha nesta aventura.</p>
  }
  const say = async () => {
    const line = text.trim()
    if (!line || !chosen || sending) return
    setSending(true)
    try {
      await coop.speakAsNpc(chosen, line)
      setText('')
    } catch { /* erro aparece no painel */ } finally {
      setSending(false)
    }
  }
  return (
    <div className="flex flex-col gap-1">
      <span className={label}>Falar como NPC</span>
      <div className="flex flex-wrap gap-1">
        <select value={chosen} onChange={(e) => setNpc(e.target.value)} aria-label="NPC que fala"
          className={`${field} max-w-[10rem] text-xs`}>
          {cast.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
        </select>
        <input type="text" value={text} maxLength={400} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent?.isComposing) { e.preventDefault(); say() }
          }}
          placeholder="A fala do NPC, nas palavras dele" aria-label="Fala do NPC"
          className={`${field} min-w-[8rem] flex-1`} />
        <button type="button" className={btn} disabled={!text.trim() || sending || busy} onClick={say}>Falar</button>
      </div>
      <span className="text-[11px] text-muted">
        {inRound ? 'Entra na narração desta rodada como fala dele.' : 'Entra na história agora, com o nome dele, sem gastar narração.'}
      </span>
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

  const giveBack = async (intent) => {
    const reply = await promptDialog(`Recado para ${intent.username} (por que a ação voltou):`, '', { title: 'Devolver a ação', confirmLabel: 'Devolver', multiline: true })
    if (reply === null) return
    quiet(coop.mark(intent.username, { status: 'returned', reply }))
  }

  return (
    <details className="mt-1 rounded-lg border border-subtle bg-elevated px-3 py-2">
      <summary className="cursor-pointer text-xs text-secondary">Ferramentas do mestre</summary>
      <div className="mt-2 flex flex-col gap-2">
        {(round.intents || []).length > 0 && <div className={label}>Ações prontas</div>}
        {(round.intents || []).map((it) => (
          <div key={it.username} className="flex items-start justify-between gap-2">
            <p className="min-w-0 break-words text-sm text-primary">
              <span className="text-[10px] font-bold uppercase text-accent-pri">{it.username} · {({ do: 'ação', say: 'fala', story: 'história' })[it.type] || it.type}</span>{' '}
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
        {(round.absent || []).filter((s) => !s.timed_out).map((s) => (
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
        {(round.npc_lines || []).map((row, index) => (
          <div key={`${index}-${row.npc}`} className="flex items-start justify-between gap-2 text-sm">
            <p className="min-w-0 break-words text-primary">
              <span className="text-[10px] font-bold uppercase text-info">{row.npc} (NPC)</span> “{row.text}”
            </p>
            <button type="button" className={btn} disabled={!open || busy}
              onClick={() => quiet(coop.removeNpcLine(index))}>Tirar</button>
          </div>
        ))}
        {open && <NpcSpeak coop={coop} busy={busy} inRound />}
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
  if (view.me?.dead) return null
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
    ? <p className="text-xs text-muted">Escreva sua ação abaixo. Cada um rola o próprio dado e a rodada é narrada de uma vez.</p>
    : null
}

/** Quem morreu de vez: o próprio jogador vê o motivo e recomeça na mesma campanha. */
function Fallen({ coop, view, busy, onNewCharacter }) {
  const [working, setWorking] = useState(false)
  // Com a aventura encerrada (mesa inteira caída) quem fala é a tela de fim.
  const dead = view.me?.dead && !view.me.dead.table_over ? view.me.dead : null
  const others = (view.fallen || []).filter((row) => row.username !== view.me?.username)
  const again = async () => {
    if (working) return
    setWorking(true)
    try {
      await coop.retire()
      onNewCharacter?.()
    } catch { /* erro aparece no painel */ } finally {
      setWorking(false)
    }
  }
  if (!dead && others.length === 0) return null
  return (
    <div className="flex flex-col gap-1">
      {dead && (
        <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-danger-500/40 bg-danger-950/50 px-3 py-1.5 text-sm text-danger-200">
          <span className="min-w-0 flex-1">
            <strong>{dead.character}</strong> morreu ({dead.why}). A mesa continua; você pode voltar com outro personagem.
          </span>
          <button type="button" className={btnPri} disabled={working || busy} onClick={again}>
            Criar novo personagem
          </button>
        </div>
      )}
      {others.map((row) => (
        <p key={row.username} className="text-[11px] text-muted">
          {row.character} ({row.username}) morreu: {row.why}.
        </p>
      ))}
    </div>
  )
}

/** Modo turno: de quem é a vez, quanto tempo resta e o "Pular vez" do dono. */
function TurnRow({ coop, view, busy }) {
  const turn = view.turn
  const left = useCountdown(turn?.timeout_s ? turn.remaining_s : null, coop.stamp)
  const refreshRef = useRef(coop.refresh)
  refreshRef.current = coop.refresh
  const zero = left === 0
  useEffect(() => {
    if (!zero) return undefined
    // O tempo da vez acabou: reler faz o servidor passar a vez adiante. Se ele
    // ainda não pôde (narração em curso), a próxima leitura tenta de novo.
    const timer = setTimeout(() => quiet(refreshRef.current()), 1500)
    return () => clearTimeout(timer)
  }, [zero, coop.stamp])
  if (!turn || !view.shared) return null
  const mineNow = turn.user === view.me?.username
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <span className={label}>Vez</span>
      <span className={mineNow ? 'font-semibold text-accent-pri' : 'text-secondary'}>
        {mineNow ? 'sua' : `${turn.character}${turn.character !== turn.user ? ` (${turn.user})` : ''}`}
      </span>
      {left != null && (
        <span className={`tabular-nums ${left <= 10 ? 'font-semibold text-danger-300' : 'text-muted'}`}
          title="Quando o tempo acaba, a vez passa adiante" aria-live="off">
          ⏱ {clockText(left)}
        </span>
      )}
      {turn.can_skip && (
        <button type="button" className={btn} disabled={busy} onClick={() => quiet(coop.skipTurn())}
          title="Passa a vez para o próximo jogador. Fica registrado no chat da mesa.">
          Pular vez
        </button>
      )}
    </div>
  )
}

/** Painel compacto acima da barra de entrada. `coop` é o retorno de useCoopTable.
 * `onNewCharacter` abre a ficha para quem perdeu o personagem. */
export function CoopPanel({ coop, busy = false, onResolve, onNewCharacter }) {
  const [showInvites, setShowInvites] = useState(false)
  const view = coop?.view
  const round = view?.round || null
  const timer = round?.timer || null
  const left = useCountdown(timer?.running ? timer.remaining_s : null, coop?.stamp || 0)
  const firedRef = useRef('')
  const liveRef = useRef({})
  liveRef.current = { view, onResolve, refresh: coop?.refresh }

  // Cronômetro zerado: a mesa relê e uma aba dispara a narração (as outras
  // esperam a vez delas; o servidor só aceita uma). Com mestre, só quando a mesa
  // combinou "resolver sozinho"; senão a rodada espera o botão dele.
  const zero = left === 0
  const roundId = round?.id || ''
  useEffect(() => {
    if (!zero || !roundId) return undefined
    // `null`: esta aba só relê (a mesa espera o mestre, ou não tenho lugar).
    const delay = timerResolveDelay(liveRef.current.view)
    const timerId = setTimeout(async () => {
      const { refresh, onResolve: resolve } = liveRef.current
      const now = (await refresh?.())?.round
      if (delay == null || firedRef.current === roundId || !resolve) return
      if (!now || now.id !== roundId || now.status !== 'open') return
      if (!now.timer?.expired || !now.can_resolve) return
      firedRef.current = roundId
      resolve(roundId)
    }, delay ?? 400)
    return () => clearTimeout(timerId)
  }, [zero, roundId])

  if (!view) return null
  const owner = !!view.me?.is_owner
  const err = coop.error ? (
    <p role="alert" className="mt-1 text-xs text-red-400">
      {coop.error}{' '}
      <button type="button" className="underline" onClick={coop.clearError}>ok</button>
    </p>
  ) : null

  if (!view.enabled) {
    // Aventura solo de quem não é dono: nada a mostrar.
    if (!owner && !view.shared) return null
    return (
      <section aria-label="Mesa compartilhada" className="play-table-panel border-t border-subtle bg-surface/95 px-4 py-1.5">
        <div className="mx-auto flex w-full max-w-4xl flex-col gap-1 2xl:max-w-5xl">
          {owner && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className={label}>Mesa</span>
              <button type="button" className={btn} disabled={busy}
                onClick={() => quiet(coop.setConfig({ enabled: true }))}>Ativar rodada simultânea</button>
              <button type="button" className={btn} aria-expanded={showInvites}
                onClick={() => setShowInvites((v) => !v)}>Convite</button>
            </div>
          )}
          {showInvites && owner && <Invites coop={coop} />}
          <TurnRow coop={coop} view={view} busy={busy} />
          <Fallen coop={coop} view={view} busy={busy} onNewCharacter={onNewCharacter} />
          {owner && (view.shared || view.dm_mode) && (
            <details className="rounded-lg border border-subtle bg-elevated px-3 py-2">
              <summary className="cursor-pointer text-xs text-secondary">Ferramentas do mestre</summary>
              <div className="mt-2"><NpcSpeak coop={coop} busy={busy} inRound={false} /></div>
            </details>
          )}
          {view.shared && <Chat coop={coop} />}
          {err}
        </div>
      </section>
    )
  }

  const resolving = round.status === 'resolving'
  const rows = seatRows(round)

  return (
    <section aria-label="Rodada simultânea" className="play-table-panel play-table-round border-t border-subtle bg-surface/95 px-4 py-2">
      <div className="mx-auto flex w-full max-w-4xl flex-col gap-1.5 2xl:max-w-5xl">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className={label}>Rodada {round.number || 1}</span>
          <span className="text-xs text-secondary" aria-live="polite">{roundSummary(round)}</span>
          {timer && !resolving && (
            <span
              className={`rounded-full border px-2 py-0.5 text-[11px] tabular-nums ${timer.running && left != null && left <= 10
                ? 'border-danger-500/50 font-semibold text-danger-300'
                : 'border-subtle text-secondary'}`}
              title={timerChipTitle(view)}
            >
              {timerChipText(timer, left)}
            </span>
          )}
          {owner && timer && !resolving && (
            <button type="button" aria-pressed={!!timer.paused} disabled={busy}
              onClick={() => quiet(coop.pauseTimer(!timer.paused))}
              title={timer.paused ? 'O tempo volta a contar de onde parou' : 'Segura o tempo desta rodada'}
              className="min-h-8 rounded-full border border-subtle px-2 text-[11px] text-muted hover:text-primary disabled:opacity-40">
              {timer.paused ? '▶ Retomar' : '⏸ Pausar'}
            </button>
          )}
          {owner && (
            <div className="ml-auto flex flex-wrap items-center gap-1" role="group" aria-label="Regras da rodada">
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
              <select value={view.round_timer_s || 0} aria-label="Cronômetro da rodada"
                onChange={(e) => quiet(coop.setConfig({ round_timer_s: Number(e.target.value) }))}
                className="min-h-8 rounded-full border border-subtle bg-transparent px-2 text-[11px] text-muted">
                {TIMER_OPTIONS.map((s) => (
                  <option key={s} value={s}>{s ? `⏱ ${timerLabel(s)}` : '⏱ sem tempo'}</option>
                ))}
              </select>
              {showsGmTimeout(view) && (
                <select value={view.gm_timeout || 'resolve'} aria-label="Quando o tempo acaba"
                  title="O que acontece quando o cronômetro zera numa mesa com mestre"
                  onChange={(e) => quiet(coop.setConfig({ gm_timeout: e.target.value }))}
                  className="min-h-8 rounded-full border border-subtle bg-transparent px-2 text-[11px] text-muted">
                  {GM_TIMEOUT_OPTIONS.map((value) => (
                    <option key={value} value={value}>Tempo esgotado: {gmTimeoutLabel(value).toLowerCase()}</option>
                  ))}
                </select>
              )}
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
        {/* O dono já lê a regra no seletor; para os jogadores ela vem escrita. */}
        {view.gm_timeout_text && !owner && <p className="text-[11px] text-muted">{view.gm_timeout_text}</p>}
        {showInvites && owner && <Invites coop={coop} />}
        <Fallen coop={coop} view={view} busy={busy} onNewCharacter={onNewCharacter} />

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
