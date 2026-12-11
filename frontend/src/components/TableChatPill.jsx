import { MessagesSquare } from 'lucide-react'

/** Pílula "Chat" da barra da cena: abre o chat da mesa e mostra quantas
 * mensagens chegaram desde a última vez que o jogador olhou. Só aparece em
 * aventura compartilhada (sem `onClick`, não renderiza). */
export default function TableChatPill({ onClick, unread = 0 }) {
  if (!onClick) return null
  const count = Math.max(0, Number(unread) || 0)
  const title = count
    ? `Chat da mesa: ${count} ${count === 1 ? 'mensagem nova' : 'mensagens novas'}`
    : 'Chat da mesa: conversa fora da história'
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-label={title}
      className="relative inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-full border border-subtle bg-elevated px-2 text-xs font-semibold text-primary shadow-sm transition hover:border-accent-pri/60 hover:bg-surface sm:min-h-8 sm:min-w-0 sm:px-3"
    >
      <MessagesSquare className="h-4 w-4 text-accent-pri" aria-hidden="true" />
      <span className="hidden sm:inline">Chat</span>
      {count > 0 && (
        <span
          aria-hidden="true"
          className="absolute -right-1 -top-1 min-w-[1.1rem] rounded-full bg-accent-pri px-1 text-center text-[10px] font-bold leading-[1.1rem] text-canvas sm:static sm:ml-0.5"
        >
          {count > 99 ? '99+' : count}
        </span>
      )}
    </button>
  )
}
