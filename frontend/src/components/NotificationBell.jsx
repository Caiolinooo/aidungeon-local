import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Bell, X } from 'lucide-react'
import { useDialog } from '../hooks/useDialog.js'
import { headerBtnCls, panelTitleCls } from './modalUi.jsx'

import { listNotifications, markNotificationsRead } from '../api/community.js'
import { timeAgo } from './catalog/catalogView.js'
import { createNotificationsStore, floatingBellHidden } from './notificationsStore.js'
import { badgeText, notificationView } from './notificationsView.js'

export const OPEN_NOTIFICATIONS_EVENT = 'aidl:open-notifications'

// Um estoque por aba: todo sino montado lê daqui (ver notificationsStore.js).
const store = createNotificationsStore({
  fetchList: () => listNotifications(30),
  isHidden: () => document.hidden,
  onVisible: (fn) => {
    const onChange = () => { if (!document.hidden) fn() }
    document.addEventListener('visibilitychange', onChange)
    return () => document.removeEventListener('visibilitychange', onChange)
  },
})

export function useNotifications() {
  return useSyncExternalStore(store.subscribe, store.getSnapshot)
}

// O menu da partida abre os avisos por aqui; quem responde é o sino da moldura.
export function openNotifications() {
  window.dispatchEvent(new Event(OPEN_NOTIFICATIONS_EVENT))
}

function markRead(ids) {
  store.markReadLocal(ids)
  markNotificationsRead(ids).then(() => store.refresh()).catch(() => store.refresh())
}

const panelBase = 'z-50 flex max-h-[min(70dvh,28rem)] animate-modal-in flex-col overflow-hidden rounded-2xl border border-subtle bg-surface shadow-2xl outline-none'

function NotificationPanel({ data, onClose, className }) {
  const navigate = useNavigate()
  const follow = (item) => {
    onClose()
    if (!item.read_at) markRead([item.id])
    navigate(notificationView(item).to)
  }
  // Esc fecha, Tab fica dentro da caixa e o foco volta ao sino.
  const dialogRef = useDialog(true, onClose)
  return (
    <div ref={dialogRef} role="dialog" aria-label="Avisos" tabIndex={-1} data-testid="notification-panel" className={`${panelBase} ${className}`}>
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle py-1 pl-4 pr-1.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <Bell className="h-5 w-5 shrink-0 text-accent-pri" aria-hidden="true" />
          <h2 className={panelTitleCls}>Avisos</h2>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {data.unread > 0 && (
            <button type="button" onClick={() => markRead()} data-dialog-chrome="" className="min-h-11 px-1 text-xs text-accent-pri hover:underline">
              Marcar tudo como lido
            </button>
          )}
          <button type="button" onClick={onClose} aria-label="Fechar avisos" data-dialog-chrome="" className={headerBtnCls}>
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>
      </div>
      {data.items.length === 0 ? (
        <div className="flex flex-col items-center gap-1.5 px-4 py-8 text-center" role="status">
          <Bell className="h-6 w-6 text-muted" aria-hidden="true" />
          <p className="text-sm font-medium text-secondary">Nenhum aviso por enquanto</p>
          <p className="text-xs text-muted">Novidades dos mundos e das mesas que você acompanha aparecem aqui.</p>
        </div>
      ) : (
        <ul className="overflow-y-auto">
          {data.items.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                onClick={() => follow(item)}
                className="flex min-h-11 w-full items-start gap-2 px-4 py-2.5 text-left text-sm hover:bg-elevated"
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
  )
}

// Fecha com Esc e com um toque fora da caixa.
function useDismiss(open, boxRef, close) {
  useEffect(() => {
    if (!open) return undefined
    const onDown = (event) => {
      if (boxRef.current && !boxRef.current.contains(event.target)) close()
    }
    const onKey = (event) => { if (event.key === 'Escape') close() }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open, boxRef, close])
}

const defaultBtn = 'relative flex h-10 w-10 items-center justify-center rounded-lg border border-subtle text-secondary hover:bg-elevated hover:text-primary'

// Sino de avisos: versão nova de um mundo salvo ou jogado, resposta a uma
// avaliação, remix de um mundo meu, quem começou a me seguir e cena que um
// jogador da minha mesa compartilhou. Tudo vem do próprio servidor
// (GET /api/notifications), relido a cada minuto para a aba inteira.
export default function NotificationBell({ className = '' }) {
  const data = useNotifications()
  const [open, setOpen] = useState(false)
  const boxRef = useRef(null)
  const close = useRef(() => setOpen(false)).current
  useDismiss(open, boxRef, close)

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
        onClick={() => { setOpen((value) => !value); if (!open) store.refresh() }}
        className={className || defaultBtn}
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
        <NotificationPanel
          data={data}
          onClose={close}
          className="fixed inset-x-3 top-16 sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:w-[22rem]"
        />
      )}
    </div>
  )
}

// Sino da moldura (App.jsx), para as telas que não têm um no cabeçalho.
// `mode="float"`: botão no canto de cima, que some quando a página rola.
// `mode="menu"`: sem botão (partida); os avisos abrem pelo menu "Mais ações".
export function ShellBell({ mode = 'float' }) {
  const data = useNotifications()
  const location = useLocation()
  const [open, setOpen] = useState(false)
  const [hidden, setHidden] = useState(false)
  const boxRef = useRef(null)
  const close = useRef(() => setOpen(false)).current
  useDismiss(open, boxRef, close)

  useEffect(() => {
    const onOpen = () => { setOpen(true); store.refresh() }
    window.addEventListener(OPEN_NOTIFICATIONS_EVENT, onOpen)
    return () => window.removeEventListener(OPEN_NOTIFICATIONS_EVENT, onOpen)
  }, [])

  // Tela nova começa no topo, com o sino à vista e a caixa fechada.
  useEffect(() => { setHidden(false); setOpen(false) }, [location.pathname])

  useEffect(() => {
    if (mode !== 'float') return undefined
    const onScroll = (event) => {
      const el = event.target === document ? document.scrollingElement : event.target
      if (!el || typeof el.scrollTop !== 'number' || boxRef.current?.contains(el)) return
      setHidden((current) => floatingBellHidden({
        scrollTop: el.scrollTop, clientHeight: el.clientHeight, viewportHeight: window.innerHeight,
      }, current))
    }
    document.addEventListener('scroll', onScroll, true)
    return () => document.removeEventListener('scroll', onScroll, true)
  }, [mode])

  const badge = badgeText(data.unread)
  const showButton = mode === 'float' && (!hidden || open)
  return (
    <div
      ref={boxRef}
      data-testid="shell-bell"
      className="pointer-events-none absolute right-3 top-[max(0.5rem,env(safe-area-inset-top))] z-30 flex flex-col items-end"
    >
      {mode === 'float' && (
        <button
          type="button"
          data-testid="notification-bell"
          aria-haspopup="true"
          aria-expanded={open}
          aria-label={data.unread ? `Avisos: ${data.unread} não lidos` : 'Avisos'}
          title="Avisos"
          tabIndex={showButton ? 0 : -1}
          onClick={() => { setOpen((value) => !value); if (!open) store.refresh() }}
          className={`relative flex h-10 w-10 items-center justify-center rounded-full border border-subtle bg-surface text-secondary shadow-lg transition hover:bg-elevated hover:text-primary ${
            showButton ? 'pointer-events-auto opacity-100' : 'opacity-0'
          }`}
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
      )}
      {open && (
        <NotificationPanel
          data={data}
          onClose={close}
          className={`pointer-events-auto fixed inset-x-3 top-16 sm:static sm:inset-x-auto sm:w-[22rem] ${mode === 'float' ? 'sm:mt-2' : 'sm:mt-12'}`}
        />
      )}
    </div>
  )
}

// Ponto no botão "Mais ações" da partida quando há aviso não lido. Ocupa zero
// espaço: o cabeçalho não muda de largura.
export function MenuUnreadDot() {
  const { unread } = useNotifications()
  if (!unread) return null
  return (
    <span className="relative h-0 w-0" data-testid="menu-unread-dot">
      <span className="absolute -left-1.5 -top-3 h-2.5 w-2.5 rounded-full border-2 border-canvas bg-accent-pri" aria-hidden="true" />
      <span className="sr-only">Há avisos não lidos</span>
    </span>
  )
}

// Texto do item "Avisos" no menu da partida.
export function NotificationsMenuLabel() {
  const { unread } = useNotifications()
  const badge = badgeText(unread)
  return (
    <>
      Avisos
      {badge && (
        <span className="ml-2 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-accent-pri px-1 align-middle text-[10px] font-bold leading-none text-canvas">
          {badge}
        </span>
      )}
    </>
  )
}

export { Bell as NotificationsIcon }
