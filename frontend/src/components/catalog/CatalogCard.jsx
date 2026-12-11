import { Bookmark } from 'lucide-react'

import { cardBadges, cardStats, coverSrc, ratingText } from './catalogView.js'

const TONE = {
  accent: 'border-emerald-800 text-emerald-300',
  warn: 'border-amber-800 text-amber-300',
  muted: 'border-zinc-700 text-zinc-400',
}

// Cartão de uma publicação. Usado na lista, nas fileiras, no perfil e como
// prévia ao publicar (`preview`: sem cliques).
export default function CatalogCard({
  item, selected = false, compact = false, preview = false, note = '',
  onOpen, onTag, onAuthor,
}) {
  const src = coverSrc(item.cover_image)
  const badges = cardBadges(item)
  const open = () => { if (!preview) onOpen?.(item) }
  const stop = (fn) => (event) => {
    event.stopPropagation()
    if (!preview) fn?.()
  }
  return (
    <div
      role={preview ? undefined : 'button'}
      tabIndex={preview ? undefined : 0}
      data-testid="catalog-card"
      onClick={open}
      onKeyDown={(event) => { if (event.key === 'Enter' && event.target === event.currentTarget) open() }}
      className={`flex w-full min-w-0 gap-3 rounded-lg border p-3 text-left ${
        preview ? '' : 'cursor-pointer hover:border-zinc-600'
      } ${selected ? 'border-emerald-700 bg-zinc-950' : 'border-zinc-800 bg-zinc-900'} ${
        compact ? 'flex-col' : ''
      }`}
    >
      {src ? (
        <img src={src} alt="" className={`shrink-0 rounded-md object-cover ${compact ? 'h-24 w-full' : 'h-16 w-24'}`} />
      ) : (
        <div className={`flex shrink-0 items-center justify-center rounded-md bg-zinc-800 text-lg font-semibold text-zinc-400 ${compact ? 'h-24 w-full' : 'h-16 w-24'}`}>
          {(item.title || '?').slice(0, 1)}
        </div>
      )}
      <div className="min-w-0 flex-1">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1 truncate font-medium text-zinc-100">{item.title}</div>
          {item.bookmarked && <Bookmark className="h-4 w-4 shrink-0 fill-current text-emerald-400" aria-label="Salvo" />}
        </div>
        {item.owner && (
          <button
            type="button"
            disabled={preview}
            onClick={stop(() => onAuthor?.(item.owner))}
            title={`Ver só o que ${item.owner} publicou`}
            className="max-w-full truncate text-xs text-emerald-400 enabled:hover:underline"
          >
            por {item.owner}
          </button>
        )}
        {!compact && (
          <p className="line-clamp-2 text-sm text-zinc-400">{item.description || 'Sem descrição'}</p>
        )}
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-zinc-500">
          <span>v{item.latest_version}</span>
          <span className={item.rating_count ? 'text-amber-300' : ''}>{ratingText(item.rating_avg, item.rating_count)}</span>
          {cardStats(item).map((text) => <span key={text}>{text}</span>)}
          {note && <span className="text-zinc-400">{note}</span>}
        </div>
        {(badges.length > 0 || (item.tags || []).length > 0) && (
          <div className="mt-1 flex flex-wrap gap-1">
            {badges.map((badge) => (
              <span key={badge.label} className={`rounded-full border px-2 py-0.5 text-xs ${TONE[badge.tone]}`}>
                {badge.label}
              </span>
            ))}
            {!compact && (item.tags || []).map((tag) => (
              <button
                key={tag}
                type="button"
                disabled={preview}
                onClick={stop(() => onTag?.(tag))}
                className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-300 enabled:hover:border-emerald-700"
              >
                {tag}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
