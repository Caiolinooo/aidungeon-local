import {
  Activity, Bandage, BookOpen, Coins, Heart, Hourglass, Map as MapIcon, MapPin, ScrollText,
  Sparkles, Swords, UserRound,
} from 'lucide-react'
import { presentHud } from './turnResultView.js'

function parseSheet(sheet) {
  if (!sheet) return {}
  if (typeof sheet === 'object') return sheet
  if (typeof sheet !== 'string') return {}
  try {
    const parsed = JSON.parse(sheet)
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
}

const PRIORITY = /(hp|health|vida|mana|energy|energia|vigor|stamina|gold|ouro|sanity|sanidade|stress|stress)/i

function statsFrom(profile, state, sheet) {
  const out = []
  const widgets = (profile?.widgets ?? []).filter((w) => w.type === 'stats')
  for (const widget of widgets) {
    const values = state?.[widget.id]
    if (!values || typeof values !== 'object') continue
    for (const stat of widget.stats ?? []) {
      const value = values[stat.name] ?? stat.value
      if (value == null) continue
      out.push({
        name: stat.name,
        value,
        max: stat.max,
        priority: PRIORITY.test(stat.name),
      })
    }
  }
  if (out.length === 0 && sheet.stats && typeof sheet.stats === 'object') {
    for (const [name, raw] of Object.entries(sheet.stats)) {
      const value = Number(raw)
      if (!Number.isFinite(value)) continue
      out.push({ name, value, max: null, priority: PRIORITY.test(name) })
    }
  }
  const chosen = out.filter((stat) => stat.priority)
  for (const stat of out) {
    if (chosen.length >= 4) break
    if (!chosen.includes(stat)) chosen.push(stat)
  }
  return chosen.slice(0, 4)
}

// Com o motor ligado, PV e ouro já aparecem como barra; o chip do perfil
// com o mesmo nome sairia duplicado.
const ENGINE_HP = /^(hp|pv|vida|health)$/i
const ENGINE_GOLD = /^(gold|ouro)$/i

function engineDuplicate(engine, name) {
  if (!engine) return false
  const key = String(name ?? '').trim()
  return (Boolean(engine.hp) && ENGINE_HP.test(key)) || (Boolean(engine.gold) && ENGINE_GOLD.test(key))
}

const CHIP = 'inline-flex min-h-11 sm:min-h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-[11px]'

function Bar({ pct, className }) {
  if (pct == null) return null
  return (
    <span className="relative block h-1.5 w-12 shrink-0 overflow-hidden rounded-full bg-subtle/60 sm:w-14" aria-hidden="true">
      <span className={`absolute inset-y-0 left-0 rounded-full ${className}`} style={{ width: `${Math.round(pct * 100)}%` }} />
    </span>
  )
}

function Shortcut({ icon: Icon, label, title, onClick }) {
  if (!onClick) return null
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-label={title}
      className="inline-flex min-h-11 min-w-11 sm:min-h-7 sm:min-w-0 shrink-0 items-center justify-center gap-1 rounded-full border border-subtle bg-elevated/80 px-2 text-[11px] font-semibold text-secondary hover:border-accent-pri/60 hover:text-primary transition sm:px-2.5"
    >
      <Icon className="h-4 w-4 sm:h-3 sm:w-3 text-accent-pri" />
      <span className="hidden sm:inline">{label}</span>
    </button>
  )
}

const TONE = {
  neutral: 'border-subtle bg-elevated/80 text-secondary',
  info: 'border-info/30 bg-info/10 text-info',
  good: 'border-accent-pri/35 bg-accent-pri/10 text-accent-pri',
  warn: 'border-warn-600/40 bg-warn-950/40 text-warn-200',
  danger: 'border-danger-500/40 bg-danger-950/50 text-danger-300',
}

export default function MiniHud({
  profile,
  state,
  playerCard,
  location,
  hud: rawHud,
  onOpenCharacter,
  onOpenJournal,
  onOpenMap,
}) {
  const engine = presentHud(rawHud)
  const place = location || engine?.here || ''
  const sheet = parseSheet(playerCard?.sheet)
  const body = sheet.body_state && typeof sheet.body_state === 'object'
    ? sheet.body_state
    : {}
  const pain = Number(body.pain ?? 0)
  const conditions = (Array.isArray(body.conditions) ? body.conditions : [])
    .filter((condition) => condition?.active && condition?.scene_visible !== false)
  const stats = statsFrom(profile, state, sheet)
    .filter((stat) => !engineDuplicate(engine, stat.name))
  const hud = Array.isArray(state?._hud) ? state._hud : []
  const title = playerCard?.title || ''

  const hasShortcuts = Boolean(onOpenCharacter || onOpenJournal || onOpenMap)
  const hasAnything = stats.length > 0 || pain > 0 || conditions.length > 0
    || hud.length > 0 || Boolean(place) || Boolean(title)
    || Boolean(engine) || hasShortcuts
  if (!hasAnything) return null

  const conditionText = conditions
    .slice(0, 4)
    .map((condition) => {
      const where = condition.location ? ` (${condition.location})` : ''
      return `${condition.description || condition.kind || 'condição'}${where}`
    })
    .join(' · ')

  return (
    <div className="shrink-0 border-b border-subtle/60 bg-surface/75 px-3 py-1.5 backdrop-blur">
      <div className="mx-auto flex w-full min-w-0 max-w-[1680px] items-center gap-1.5">
      <div
        className="flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        role="group"
        aria-label="Cena atual"
      >
        {engine?.hp && (
          <span
            title={engine.hp.max != null ? `Pontos de vida: ${engine.hp.value}/${engine.hp.max}` : `Pontos de vida: ${engine.hp.value}`}
            className={`${CHIP} ${engine.hp.down || engine.hp.low ? TONE.danger : TONE.neutral}`}
          >
            <Heart className="h-3 w-3 text-danger-400" />
            <Bar pct={engine.hp.pct} className={engine.hp.low ? 'bg-danger-500' : 'bg-danger-400'} />
            <span className="font-bold tabular-nums">{engine.hp.value}</span>
            {engine.hp.max != null && <span className="opacity-60">/{engine.hp.max}</span>}
            {engine.hp.down && <span className="font-semibold">Caído</span>}
          </span>
        )}

        {engine?.level && (
          <span
            title={[
              `Nível ${engine.level.value}`,
              engine.level.title,
              engine.level.xp != null
                ? `${engine.level.xp}${engine.level.next != null ? `/${engine.level.next}` : ''} XP`
                : '',
            ].filter(Boolean).join(' · ')}
            className={`${CHIP} ${TONE.neutral}`}
          >
            <Sparkles className="h-3 w-3 text-accent-pri" />
            <span className="font-bold">Nv {engine.level.value}</span>
            <Bar pct={engine.level.pct} className="bg-accent-pri" />
          </span>
        )}

        {engine?.gold && (
          <span title={`${engine.gold.currency}: ${engine.gold.value}`} className={`${CHIP} ${TONE.neutral}`}>
            <Coins className="h-3 w-3 text-accent-gld" />
            <span className="font-bold tabular-nums">{engine.gold.value}</span>
          </span>
        )}

        {engine?.foes.length > 0 && (
          <span title={`Em combate: ${engine.foes.join(', ')}`} className={`${CHIP} max-w-[12rem] ${TONE.danger}`}>
            <Swords className="h-3 w-3 shrink-0" />
            <span className="truncate">{engine.foes.join(', ')}</span>
          </span>
        )}

        {engine?.quest && (
          <button
            type="button"
            onClick={onOpenJournal}
            disabled={!onOpenJournal}
            title={`Missão: ${engine.quest.title}${engine.quest.progress ? ` (${engine.quest.progress})` : ''}${
              engine.questsOpen > 1 ? ` · ${engine.questsOpen} abertas` : ''}`}
            className={`${CHIP} max-w-[16rem] ${TONE.good} hover:border-accent-pri/70 transition disabled:cursor-default`}
          >
            <ScrollText className="h-3 w-3 shrink-0" />
            <span className="truncate">{engine.quest.title}</span>
            {engine.quest.progress && (
              <span className="shrink-0 font-bold tabular-nums">{engine.quest.progress}</span>
            )}
          </button>
        )}

        {engine?.turn != null && (
          <span title={`Turno ${engine.turn}`} className={`${CHIP} ${TONE.neutral}`}>
            <Hourglass className="h-3 w-3 opacity-70" />
            <span className="font-semibold tabular-nums">T{engine.turn}</span>
          </span>
        )}

        {place && (
          <span
            title={engine?.region ? `${place} · ${engine.region}` : place}
            className={`${CHIP} max-w-[14rem] font-semibold ${TONE.info}`}
          >
            <MapPin className="h-3 w-3 shrink-0" />
            <span className="truncate">{place}</span>
          </span>
        )}

        {title && (
          <button
            type="button"
            onClick={onOpenCharacter}
            title="Abrir a ficha do personagem"
            className="inline-flex min-h-11 sm:min-h-7 shrink-0 items-center gap-1 rounded-full border border-subtle bg-elevated/80 px-2.5 text-[11px] font-semibold text-primary hover:border-accent-pri/60 transition"
          >
            <UserRound className="h-3 w-3 text-accent-pri" />
            <span className="max-w-[10rem] truncate">{title}</span>
          </button>
        )}

        {stats.map((stat) => {
          const max = Number(stat.max)
          const value = Number(stat.value)
          const pct = Number.isFinite(max) && max > 0 ? (value / max) * 100 : null
          const low = pct !== null && pct <= 25
          return (
            <span
              key={stat.name}
              title={pct !== null ? `${stat.name}: ${value}/${max}` : `${stat.name}: ${value}`}
              className={`inline-flex min-h-11 sm:min-h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-[11px] ${
                low ? TONE.danger : TONE.neutral
              }`}
            >
              <Activity className="h-3 w-3 opacity-70" />
              <span className="font-semibold uppercase tracking-wide opacity-80">{stat.name}</span>
              <span className="font-bold tabular-nums">{stat.value}</span>
              {Number.isFinite(max) && <span className="opacity-60">/{max}</span>}
            </span>
          )
        })}

        {(pain > 0 || conditions.length > 0) && (
          <span
            title={conditionText || `Dor ${pain}/10`}
            className={`inline-flex min-h-11 sm:min-h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-[11px] ${
              pain >= 7 ? TONE.danger : TONE.warn
            }`}
          >
            <Bandage className="h-3 w-3" />
            {pain > 0 && <span>Dor {pain}/10</span>}
            {conditions.length > 0 && (
              <span className={pain > 0 ? 'opacity-80' : ''}>
                {conditions.length} cond.
              </span>
            )}
          </span>
        )}

        {hud.map((item) => (
          <span
            key={`${item.label}-${item.value}`}
            title={`${item.label}: ${item.value}`}
            className={`inline-flex min-h-11 sm:min-h-7 max-w-[16rem] shrink-0 items-center gap-1 rounded-full border px-2.5 text-[11px] ${
              TONE[item.tone] || TONE.neutral
            }`}
          >
            <span className="font-semibold uppercase tracking-wide opacity-75">{item.label}</span>
            <span className="truncate">{item.value}</span>
          </span>
        ))}
      </div>
      {hasShortcuts && (
        <div className="flex shrink-0 items-center gap-1 border-l border-subtle/60 pl-1.5">
          <Shortcut icon={UserRound} label="Personagem" title="Personagem: ficha, atributos e inventário" onClick={onOpenCharacter} />
          <Shortcut icon={BookOpen} label="Diário" title="Diário: missões e regras" onClick={onOpenJournal} />
          <Shortcut icon={MapIcon} label="Mapa" title="Mapa e locais do mundo" onClick={onOpenMap} />
        </div>
      )}
      </div>
    </div>
  )
}
