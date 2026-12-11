import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Bell } from 'lucide-react'

import { listNotifications, markNotificationsRead } from '../api/community.js'
import { timeAgo } from './catalog/catalogView.js'
import { badgeText, notificationView } from './notificationsView.js'

const POLL_MS = 60000

// Sino de avisos: versão nova de um mundo salvo ou jogado, resposta a uma
// avaliação, remix de um mundo meu e quem começou a me seguir. Tudo vem do
// próprio servidor (GET /api/notifications), relido a cada minuto.
export default function NotificationBell({ className = '' }) {
  const navigate = useNavigate()
  const [data, setData] = useState({ unread: 0, items: [] })
  const [open, setOpen] = useState(false)
  const boxRef = useRef(null)

  const load = useCallback(() => {
    listNotifications(30).then(setData).catch(() => {})
  }, [])

  useEffect(() => {
    load()
    const timer = setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    return () => clearInterval(timer)
  }, [load])

  useEffect(() => {
    if (!open) return undefined
    const onDown = (event) => {
      if (boxRef.current && !boxRef.current.contains(event.target)) setOpen(false)
    }
    const onKey = (event) => { if (event.key === 'Escape') setOpen(false) }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const markAll = () => {
    markNotificationsRead().then(() => load()).catch(() => {})
  }

  const follow = (item) => {
    setOpen(false)
    if (!item.read_at) markNotificationsRead([item.id]).then(() => load()).catch(() => {})
    navigate(notificationView(item).to)
  }

  const badge = badgeText(data.unread)
  return (
    <div ref={boxRef} className="relative">
      <button
        type="button"
        data-testid="notification-bell"
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={data.unread ? `Avisos: ${data.unread} não lidos` : 'Avisos'}
        title="Avisos"
        onClick={() => { setOpen((value) => !value); if (!open) load() }}
        className={className || 'relative flex h-10 w-10 items-center justify-center rounded-lg border border-subtle text-secondary hover:bg-elevated hover:text-primary'}
      >
        <Bell className="h-4 w-4" aria-hidden="true" />
        {badge && (
          <span
            data-testid="notification-badge"
            className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-accent-pri px-1 text-[10px] font-bold leading-none text-canvas"
          >
            {badge}
          </span>
        )}
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Avisos"
          className="fixed inset-x-3 top-16 z-50 flex max-h-[min(70dvh,28rem)] flex-col overflow-hidden rounded-xl border border-subtle bg-surface shadow-2xl sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:w-[22rem]"
        >
          <div className="flex items-center justify-between gap-2 border-b border-subtle px-3 py-2">
            <span className="text-sm font-semibold text-primary">Avisos</span>
            {data.unread > 0 && (
              <button type="button" onClick={markAll} className="text-xs text-accent-pri hover:underline">
                Marcar tudo como lido
              </button>
            )}
          </div>
          {data.items.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-muted">Nenhum aviso por enquanto.</p>
          ) : (
            <ul className="overflow-y-auto">
              {data.items.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => follow(item)}
                    className="flex w-full items-start gap-2 px-3 py-2.5 text-left text-sm hover:bg-elevated"
                  >
                    <span
                      aria-hidden="true"
                      className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${item.read_at ? 'bg-transparent' : 'bg-accent-pri'}`}
                    />
                    <span className="min-w-0 flex-1">
                      <span className={`block ${item.read_at ? 'text-secondary' : 'text-primary'}`}>
                        {notificationView(item).text}
                      </span>
                      <span className="text-xs text-muted">{timeAgo(item.created_at)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
