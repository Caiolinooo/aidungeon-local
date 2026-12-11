import { useState } from 'react'
import {
  ChevronDown, CircleArrowUp, CircleCheck, CircleX, Coins, Droplet, Eye, Flag, Footprints,
  Handshake, Heart, HeartCrack, HeartPulse, Infinity as InfinityIcon, ListChecks, MapPin,
  PackageMinus, PackagePlus, RotateCcw, ScrollText, Skull, Sparkles, Swords, TrendingUp, Trophy,
  UserMinus, UserPlus, Zap,
} from 'lucide-react'

// Efeitos como texto solto e colorido, sem caixinhas: só o resultado tem selo.
const TEXT_TONE = {
  good: 'text-accent-pri',
  bad: 'text-danger-300',
  neutral: 'text-secondary',
  info: 'text-info',
}

const ICONS = {
  CircleArrowUp, CircleCheck, CircleX, Coins, Droplet, Eye, Flag, Footprints, Handshake, Heart,
  HeartCrack, HeartPulse, Infinity: InfinityIcon, ListChecks, MapPin, PackageMinus, PackagePlus,
  RotateCcw, ScrollText, Skull, Sparkles, Swords, TrendingUp, Trophy, UserMinus, UserPlus, Zap,
}

function OutcomeBadge({ outcome }) {
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      <span
        className={`inline-flex shrink-0 items-center rounded-full border px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wide ${outcome.badgeClass}`}
      >
        {outcome.name}
      </span>
      {outcome.rank != null && (
        <span
          className="flex items-center gap-0.5"
          role="img"
          aria-label={`Faixa ${outcome.rank} de ${outcome.ladder}`}
          title={`Faixa ${outcome.rank} de ${outcome.ladder}`}
        >
          {outcome.steps.map((step) => (
            <span
              key={step.index}
              className={`block rounded-sm transition-all ${step.colorClass} ${
                step.current ? 'h-3.5 w-3 ring-1 ring-subtle' : 'h-2 w-2'
              } ${step.reached ? 'opacity-100' : 'opacity-25'}`}
            />
          ))}
        </span>
      )}
    </div>
  )
}

function EffectChip({ effect }) {
  const Icon = ICONS[effect.icon] || Sparkles
  const full = [effect.prefix, effect.label, effect.detail].filter(Boolean).join(' · ')
  return (
    <span
      title={full}
      className={`inline-flex min-w-0 max-w-full items-center gap-1 text-xs ${
        TEXT_TONE[effect.tone] || TEXT_TONE.neutral
      }`}
    >
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      {effect.prefix && <span className="shrink-0 opacity-75">{effect.prefix}:</span>}
      <span className="min-w-0 truncate font-semibold">{effect.label}</span>
      {effect.detail && <span className="min-w-0 truncate opacity-70">{effect.detail}</span>}
    </span>
  )
}

// Cartão do turno sob a ação do jogador. `view` vem de presentTurn();
// `children` é o detalhe antigo da resolução, recolhido em "Detalhes".
export default function TurnResultCard({ view, children }) {
  const [open, setOpen] = useState(false)
  if (!view) return null
  return (
    <div className="mx-4 mt-1.5 max-w-full border-l-2 border-subtle/70 py-0.5 pl-3 text-[11px] leading-snug">
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        {view.turn != null && (
          <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wide text-muted">
            Turno {view.turn}
          </span>
        )}
        {view.outcome && <OutcomeBadge outcome={view.outcome} />}
      </div>
      {view.effects.length > 0 && (
        <div className="mt-1 flex min-w-0 flex-wrap gap-x-3 gap-y-0.5">
          {view.effects.map((effect, index) => (
            <EffectChip key={`${effect.kind}-${index}`} effect={effect} />
          ))}
        </div>
      )}
      {(view.actors || []).length > 0 && (
        <ul className="mt-1 flex min-w-0 flex-col gap-1" aria-label="Resultado de cada jogador">
          {view.actors.map((actor, index) => (
            <li key={`${actor.username}-${index}`} className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
              <span className="max-w-[10rem] shrink-0 truncate text-xs font-semibold text-primary">{actor.name}</span>
              {actor.outcome && <OutcomeBadge outcome={actor.outcome} />}
              {actor.refused ? (
                <span className="min-w-0 text-xs text-warn-300" title={actor.refused}>ação recusada: {actor.refused}</span>
              ) : !actor.outcome && actor.effects.length === 0 ? (
                <span className="text-xs text-muted">sem rolagem</span>
              ) : null}
              {actor.effects.map((effect, i) => (
                <EffectChip key={`${effect.kind}-${i}`} effect={effect} />
              ))}
            </li>
          ))}
        </ul>
      )}
      {children && (
        <div className="mt-1">
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="inline-flex min-h-11 sm:min-h-6 items-center gap-1 text-[10px] font-semibold uppercase tracking-wide text-muted hover:text-primary transition"
          >
            <ChevronDown className={`h-3 w-3 transition-transform ${open ? 'rotate-180' : ''}`} />
            Detalhes
          </button>
          {open && <div className="mt-1">{children}</div>}
        </div>
      )}
    </div>
  )
}
