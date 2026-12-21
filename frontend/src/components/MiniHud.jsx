import {
  Activity, Bandage, BatteryLow, Clapperboard, Coins, Dna, Flag, Frown, GlassWater, Heart, HeartPulse, Map as MapIcon,
  ScrollText, ShowerHead, Skull, Sparkles, Swords, Toilet, UserRound, Users, Utensils,
} from 'lucide-react'
import { NEED_LABEL } from './lifeView.js'
import TableChatPill from './TableChatPill.jsx'
import { endedSeal, hudWhen, presentHud } from './turnResultView.js'

// Barra da cena, no alto da partida (como no Voyage): os atalhos Personagem,
// Diário, Mapa e Cena (leitura cinematográfica) em pílulas, depois a hora, o clima e o lugar; vida, corpo,
// nível, ouro, combate e missão à direita. Quem está na cena fica na fileira
// de cartões logo abaixo (ChatAvatarDock).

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

const ITEM = 'inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap text-xs'

const TEXT_TONE = {
  neutral: 'text-secondary',
  muted: 'text-secondary',
  info: 'text-info',
  good: 'text-accent-pri',
  warn: 'text-warn-200',
  danger: 'text-danger-300',
}

// Ícone de cada necessidade do corpo (hud.body.stages).
const NEED_ICON = {
  fome: Utensils,
  sede: GlassWater,
  energia: BatteryLow,
  higiene: ShowerHead,
  social: Users,
  diversao: Frown,
  bexiga: Toilet,
}

function Bar({ pct, className }) {
  if (pct == null) return null
  return (
    <span className="relative block h-1 w-10 shrink-0 overflow-hidden rounded-full bg-subtle sm:w-12" aria-hidden="true">
      <span className={`absolute inset-y-0 left-0 rounded-full ${className}`} style={{ width: `${Math.round(pct * 100)}%` }} />
    </span>
  )
}

function Shortcut({ icon: Icon, label, title, onClick, pressed, badge }) {
  if (!onClick) return null
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-label={title}
      aria-pressed={pressed}
      className="relative inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-full border border-subtle bg-elevated px-2 text-xs font-semibold text-primary shadow-sm transition hover:border-accent-pri/60 hover:bg-surface sm:min-h-8 sm:min-w-0 sm:px-3"
    >
      <Icon className="h-4 w-4 text-accent-pri" aria-hidden="true" />
      <span className="hidden sm:inline">{label}</span>
      {badge > 0 && (
        <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-accent-pri px-1 text-[10px] font-bold leading-none text-canvas" aria-hidden="true">
          {badge}
        </span>
      )}
    </button>
  )
}

export default function MiniHud({
  profile,
  state,
  playerCard,
  hud: rawHud,
  scene,
  onOpenCharacter,
  onOpenJournal,
  onOpenMap,
  onOpenNovel,
  novelOpen,
  onOpenChat,
  chatUnread = 0,
  characterBadge = 0,
}) {
  const engine = presentHud(rawHud)
  const place = scene?.location || engine?.here || ''
  const painting = scene?.backdrop === 'pending'
  // "20h · chuva": o relógio da HUD (relido a cada mudança do motor); sem ele, a cena.
  const when = hudWhen(engine, scene?.environment)
  const seal = endedSeal(engine)
  const placeNote = [when, painting ? 'pintando a cena…' : ''].filter(Boolean).join(' · ')
  const bodyView = engine?.body || null
  const bodyHint = (bodyView?.warnings || []).join('\n')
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

  const hasScene = Boolean(place || placeNote)
  const hasStatus = Boolean(seal || engine?.hp || engine?.level || engine?.gold || engine?.quest || bodyView)
    || (engine?.foes.length ?? 0) > 0
    || stats.length > 0 || pain > 0 || conditions.length > 0 || hud.length > 0
  const hasShortcuts = Boolean(onOpenCharacter || onOpenJournal || onOpenMap || onOpenNovel || onOpenChat)
  if (!hasScene && !hasStatus && !hasShortcuts) return null

  const conditionText = conditions
    .slice(0, 4)
    .map((condition) => {
      const where = condition.location ? ` (${condition.location})` : ''
      return `${condition.description || condition.kind || 'condição'}${where}`
    })
    .join(' · ')

  return (
    <div className="play-hud shrink-0 border-b border-subtle/60 bg-surface/60 px-2 py-1 backdrop-blur sm:px-3">
      <div className="mx-auto flex w-full min-w-0 max-w-[1680px] flex-wrap items-center gap-x-2 gap-y-1 sm:flex-nowrap">
        {hasShortcuts && (
          <div className="flex shrink-0 items-center gap-1.5">
            <Shortcut
              icon={UserRound}
              label="Personagem"
              title={characterBadge > 0 ? `Personagem: ${characterBadge} ponto(s) para gastar` : 'Personagem: ficha, atributos e inventário'}
              onClick={onOpenCharacter}
              badge={characterBadge}
            />
            <Shortcut icon={ScrollText} label="Diário" title="Diário: missões e regras" onClick={onOpenJournal} />
            <Shortcut icon={MapIcon} label="Mapa" title="Mapa e locais do mundo" onClick={onOpenMap} />
            <Shortcut
              icon={Clapperboard}
              label="Cena"
              title="Cena: leitura cinematográfica e replay, sem sair da partida"
              onClick={onOpenNovel}
              pressed={onOpenNovel ? Boolean(novelOpen) : undefined}
            />
            <TableChatPill onClick={onOpenChat} unread={chatUnread} />
          </div>
        )}

        {hasScene && (
          <div className="flex min-w-0 flex-1 items-baseline gap-2 overflow-hidden sm:max-w-[24%] sm:flex-initial" role="group" aria-label="Onde você está">
            {placeNote && (
              <span
                className="shrink-0 text-[11px] font-semibold uppercase tracking-wide text-accent-pri"
                title={engine?.clock && when === engine.clock.label ? [engine.clock.full, engine.clock.weekday, engine.clock.season].filter(Boolean).join(' · ') : undefined}
              >
                {placeNote}
              </span>
            )}
            {place && (
              <h2 className="display-serif min-w-0 truncate text-[15px] font-semibold leading-tight text-primary" title={place}>
                {place}
              </h2>
            )}
          </div>
        )}

        {hasStatus && (
          <div
            className={`flex min-h-7 min-w-0 items-center gap-3 overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden sm:min-h-8 sm:flex-1 sm:[justify-content:safe_end] ${
              hasScene ? 'max-sm:order-last max-sm:w-full' : 'max-sm:order-first max-sm:flex-1'
            }`}
            role="group"
            aria-label="Seu estado"
          >
            {seal && (
              <button
                type="button"
                onClick={onOpenJournal}
                disabled={!onOpenJournal}
                title={onOpenJournal ? `${seal.label}. Abrir o Diário` : seal.label}
                className={`${ITEM} rounded-full border px-2 py-0.5 font-semibold transition disabled:cursor-default ${
                  seal.result === 'lose'
                    ? 'border-danger-500/40 bg-danger-950/50 text-danger-300 hover:text-danger-200'
                    : 'border-accent-gld/40 bg-accent-gld/10 text-accent-gld hover:text-primary'
                }`}
              >
                {seal.result === 'lose'
                  ? <Skull className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  : <Flag className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
                <span>{seal.label}</span>
              </button>
            )}

            {engine?.hp && (
              <span
                title={engine.hp.max != null ? `Pontos de vida: ${engine.hp.value}/${engine.hp.max}` : `Pontos de vida: ${engine.hp.value}`}
                className={`${ITEM} ${engine.hp.stateLabel || engine.hp.low ? 'text-danger-300' : 'text-secondary'}`}
              >
                <Heart className="h-3.5 w-3.5 text-danger-400" aria-hidden="true" />
                <Bar pct={engine.hp.pct} className={engine.hp.low ? 'bg-danger-500' : 'bg-danger-400'} />
                <span>
                  <span className="font-semibold tabular-nums text-primary">{engine.hp.value}</span>
                  {engine.hp.max != null && <span className="text-muted">/{engine.hp.max}</span>}
                </span>
                {engine.hp.stateLabel && <span className="font-semibold" title={engine.hp.stateHint}>{engine.hp.stateLabel}</span>}
              </span>
            )}

            {bodyView?.chips.map((chip) => {
              const Icon = NEED_ICON[chip.need] || HeartPulse
              return (
                <span
                  key={`body-${chip.need}`}
                  title={[`${NEED_LABEL[chip.need] || chip.need}: ${chip.label}`, bodyHint].filter(Boolean).join('\n')}
                  className={`${ITEM} ${TEXT_TONE[chip.tone] || TEXT_TONE.neutral} ${chip.tone === 'danger' ? 'font-semibold' : ''}`}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{chip.label}</span>
                </span>
              )
            })}

            {bodyView && bodyView.chips.length === 0 && bodyView.warnings.length > 0 && (
              <span title={bodyHint} className={`${ITEM} max-w-[16rem] text-warn-200`}>
                <HeartPulse className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="truncate">{bodyView.warnings[0]}</span>
              </span>
            )}

            {bodyView?.nature && (
              <span title={bodyView.nature} className={`${ITEM} max-w-[14rem] text-info`}>
                <Dna className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="truncate">{bodyView.nature}</span>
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
                className={`${ITEM} text-secondary`}
              >
                <Sparkles className="h-3.5 w-3.5 text-accent-pri" aria-hidden="true" />
                <span className="font-semibold text-primary">Nv {engine.level.value}</span>
                <Bar pct={engine.level.pct} className="bg-accent-pri" />
              </span>
            )}

            {engine?.gold && (
              <span title={`${engine.gold.currency}: ${engine.gold.value}`} className={`${ITEM} text-primary`}>
                <Coins className="h-3.5 w-3.5 text-accent-gld" aria-hidden="true" />
                <span className="font-semibold tabular-nums">{engine.gold.value}</span>
              </span>
            )}

            {engine?.foes.length > 0 && (
              <span title={`Em combate: ${engine.foes.join(', ')}`} className={`${ITEM} max-w-[12rem] text-danger-300`}>
                <Swords className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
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
                className={`${ITEM} max-w-[16rem] rounded-full text-secondary transition hover:text-primary disabled:cursor-default`}
              >
                <ScrollText className="h-3.5 w-3.5 shrink-0 text-accent-pri" aria-hidden="true" />
                <span className="truncate">{engine.quest.title}</span>
                {engine.quest.progress && (
                  <span className="shrink-0 font-semibold tabular-nums text-accent-pri">{engine.quest.progress}</span>
                )}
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
                  className={`${ITEM} ${low ? 'text-danger-300' : 'text-secondary'}`}
                >
                  <Activity className="h-3.5 w-3.5 opacity-70" aria-hidden="true" />
                  <span className="text-muted">{stat.name}</span>
                  <span>
                    <span className="font-semibold tabular-nums text-primary">{stat.value}</span>
                    {Number.isFinite(max) && <span className="text-muted">/{max}</span>}
                  </span>
                </span>
              )
            })}

            {(pain > 0 || conditions.length > 0) && (
              <span
                title={conditionText || `Dor ${pain}/10`}
                className={`${ITEM} ${pain >= 7 ? 'text-danger-300' : 'text-warn-200'}`}
              >
                <Bandage className="h-3.5 w-3.5" aria-hidden="true" />
                {pain > 0 && <span>Dor {pain}/10</span>}
                {conditions.length > 0 && <span className={pain > 0 ? 'opacity-80' : ''}>{conditions.length} cond.</span>}
              </span>
            )}

            {hud.map((item) => (
              <span
                key={`${item.label}-${item.value}`}
                title={`${item.label}: ${item.value}`}
                className={`${ITEM} max-w-[16rem] ${TEXT_TONE[item.tone] || TEXT_TONE.neutral}`}
              >
                <span className="text-muted">{item.label}</span>
                <span className="truncate">{item.value}</span>
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
