import { useCallback, useEffect, useRef, useState } from 'react'
import { mentionsMe, myNames } from '../components/coopTable.js'
import {
  loadNotifyPref, notifyPermission, saveNotifyPref, snapshotKey, stripCount, tableEvents,
  tableSnapshot, titleWithCount,
} from './tableNotify.js'

/** Escolha do jogador sobre os avisos do navegador (por usuário, neste aparelho).
 * `blocked`: o navegador negou ou não tem avisos; a contagem no título continua. */
export function useNotifyPreference(user) {
  const [on, setOn] = useState(false)
  const [blocked, setBlocked] = useState(false)
  useEffect(() => {
    const allowed = notifyPermission() === 'granted'
    setOn(Boolean(user) && allowed && loadNotifyPref(user))
    setBlocked(false)
  }, [user])
  const toggle = useCallback(async () => {
    if (!user) return
    if (on) {
      saveNotifyPref(user, false)
      setOn(false)
      return
    }
    let permission = notifyPermission()
    if (permission === 'default') {
      try {
        permission = await Notification.requestPermission()
      } catch {
        permission = 'denied'
      }
    }
    const ok = permission === 'granted'
    saveNotifyPref(user, ok)
    setOn(ok)
    setBlocked(!ok)
  }, [user, on])
  return { on, blocked, toggle }
}

function show(event, { name, adventureId }) {
  try {
    const note = new Notification(name ? `${event.title} · ${name}` : event.title, {
      body: event.body,
      tag: `aidl-table-${adventureId}-${event.kind}`,
    })
    note.onclick = () => {
      window.focus()
      note.close()
    }
  } catch { /* navegador sem aviso: a contagem no título já foi */ }
}

/** Mesa compartilhada com a aba oculta: minha vez, rodada narrada e chat viram
 * contagem no título da aba e, para quem ligou, aviso do navegador. Voltar para
 * a aba zera a contagem. `view` e `chat` vêm do useCoopTable. */
export function useTableNotifications({ adventureId, view, chat, turnUser, name } = {}) {
  const me = view?.me?.username || ''
  const shared = Boolean(view?.shared)
  const snap = tableSnapshot({ view, chat, turnUser })
  const key = snapshotKey(snap)
  const prevRef = useRef(null)
  const countRef = useRef(0)
  const baseRef = useRef(null)
  const liveRef = useRef({})
  liveRef.current = { snap, view, chat, name }

  const clear = useCallback(() => {
    if (baseRef.current != null) document.title = baseRef.current
    baseRef.current = null
    countRef.current = 0
  }, [])

  useEffect(() => {
    prevRef.current = null
    return clear
  }, [adventureId, me, clear])

  useEffect(() => {
    if (!me || !shared) {
      prevRef.current = null
      return
    }
    const live = liveRef.current
    const prev = prevRef.current
    prevRef.current = live.snap
    if (!prev || !document.hidden) return
    const mine = myNames(live.view)
    const events = tableEvents(prev, live.snap, {
      me, chat: live.chat, mentioned: (text) => mentionsMe(text, mine),
    })
    if (events.length === 0) return
    countRef.current += events.length
    if (baseRef.current == null) baseRef.current = stripCount(document.title)
    document.title = titleWithCount(baseRef.current, countRef.current)
    if (!loadNotifyPref(me) || notifyPermission() !== 'granted') return
    for (const event of events) show(event, { name: live.name, adventureId })
  }, [key, me, shared, adventureId])

  useEffect(() => {
    const onVisible = () => { if (!document.hidden) clear() }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [clear])
}

export default useTableNotifications
