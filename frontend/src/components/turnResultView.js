// Apresentação do resultado do turno (cartão sob a ação) e da barra da cena.
// Só lê os campos do contrato 2026-12-09-turno-voyage: outcome, effects, turn
// e a resposta de /sim/hud (com clock e body do contrato 2026-12-09-mundo-vivo).
// Qualquer outra chave do payload é ignorada.

import { bodyGlance, clockLabel } from './lifeView.js'
import { environmentLabel } from './sceneEnvView.js'
import { vitalView } from './vitalView.js'

export const TIERS = [
  'impossible',
  'critical_failure',
  'failure',
  'mixed',
  'basic_success',
  'success',
  'great_success',
  'critical_success',
]

// Ícone (nome lucide-react, mapeado no componente) por kind. Kind fora desta
// lista é descartado.
export const EFFECT_ICONS = {
  hp: 'Heart',
  xp: 'Sparkles',
  level: 'CircleArrowUp',
  gold: 'Coins',
  item_gained: 'PackagePlus',
  item_lost: 'PackageMinus',
  quest_started: 'ScrollText',
  quest_progress: 'ListChecks',
  quest_done: 'CircleCheck',
  quest_failed: 'CircleX',
  faction: 'Flag',
  foe_engaged: 'Swords',
  foe_defeated: 'Skull',
  foe_fled: 'Footprints',
  foe_surrendered: 'Handshake',
  party_join: 'UserPlus',
  party_leave: 'UserMinus',
  location: 'MapPin',
  skill_level: 'TrendingUp',
  resource: 'Droplet',
  arc_revealed: 'Eye',
  event_started: 'Zap',
  down: 'HeartCrack',
  near_death: 'HeartCrack',
  stabilized: 'HeartPulse',
  ended: 'Trophy',
  // Mundo vivo: corpo, volta da morte, imortalidade e morte.
  need: 'HeartPulse',
  revive: 'RotateCcw',
  immortal: 'Infinity',
  death: 'Skull',
}

// Prefixo curto que ajuda a ler o chip quando o label sozinho é ambíguo.
const EFFECT_PREFIX = {
  quest_started: 'Nova missão',
  quest_progress: 'Missão',
  quest_done: 'Missão concluída',
  quest_failed: 'Missão falhou',
  foe_engaged: 'Combate',
  foe_defeated: 'Derrotado',
  foe_fled: 'Fugiu',
  foe_surrendered: 'Rendeu-se',
  party_join: 'Entrou no grupo',
  party_leave: 'Saiu do grupo',
  item_gained: 'Obtido',
  item_lost: 'Perdido',
  event_started: 'Evento',
}

const TONES = new Set(['good', 'bad', 'neutral', 'info'])

export const TONE_CLASS = {
  good: 'border-accent-pri/40 bg-accent-pri/10 text-accent-pri',
  bad: 'border-danger-500/40 bg-danger-950/50 text-danger-300',
  neutral: 'border-subtle bg-elevated/80 text-secondary',
  info: 'border-info/30 bg-info/10 text-info',
}

function text(value, limit) {
  if (typeof value !== 'string') return ''
  const clean = value.replace(/\s+/g, ' ').trim()
  return clean.length > limit ? `${clean.slice(0, limit - 1)}…` : clean
}

function int(value) {
  // Number(null) é 0: PV ou ouro ausentes não podem virar "0/0".
  if (value == null || value === '' || typeof value === 'boolean') return null
  const n = Number(value)
  return Number.isFinite(n) ? Math.trunc(n) : null
}

export function toneOf(tone) {
  return TONES.has(tone) ? tone : 'neutral'
}

export function effectView(effect) {
  if (!effect || typeof effect !== 'object') return null
  const kind = typeof effect.kind === 'string' ? effect.kind : ''
  if (!Object.prototype.hasOwnProperty.call(EFFECT_ICONS, kind)) return null
  const label = text(effect.label, 60)
  if (!label) return null
  const detail = text(effect.detail, 80)
  return {
    kind,
    icon: EFFECT_ICONS[kind],
    tone: toneOf(effect.tone),
    prefix: EFFECT_PREFIX[kind] || '',
    label,
    detail,
  }
}

// Cor de cada faixa da escala, do impossível ao crítico.
export const LADDER_CLASS = [
  'bg-danger-700',
  'bg-danger-500',
  'bg-danger-400',
  'bg-warn-400',
  'bg-info',
  'bg-accent-400',
  'bg-accent-pri',
  'bg-accent-gld',
]

export const BADGE_CLASS = [
  'border-danger-600/50 bg-danger-950/60 text-danger-300',
  'border-danger-500/50 bg-danger-950/50 text-danger-300',
  'border-danger-500/40 bg-danger-950/40 text-danger-300',
  'border-warn-600/40 bg-warn-950/40 text-warn-200',
  'border-info/30 bg-info/10 text-info',
  'border-accent-pri/35 bg-accent-pri/10 text-accent-pri',
  'border-accent-pri/50 bg-accent-pri/15 text-accent-pri',
  'border-accent-gld/50 bg-accent-gld/15 text-accent-gld',
]

export function outcomeView(outcome) {
  if (!outcome || typeof outcome !== 'object') return null
  const name = text(outcome.name, 40)
  if (!name) return null
  const ladder = int(outcome.ladder) || TIERS.length
  let rank = int(outcome.rank)
  if (rank == null) {
    const index = TIERS.indexOf(outcome.tier)
    rank = index >= 0 ? index + 1 : null
  }
  if (rank != null) rank = Math.min(Math.max(rank, 1), ladder)
  // Índice de cor reescalado para 8 faixas, caso a escala mude de tamanho.
  const colorIndex = rank == null
    ? (outcome.success ? 5 : 2)
    : Math.min(7, Math.round(((rank - 1) / Math.max(ladder - 1, 1)) * 7))
  return {
    name,
    tier: typeof outcome.tier === 'string' ? outcome.tier : '',
    success: Boolean(outcome.success),
    rank,
    ladder,
    badgeClass: BADGE_CLASS[colorIndex],
    steps: ladderSteps(rank, ladder),
  }
}

export function ladderSteps(rank, ladder = TIERS.length) {
  const size = Math.min(Math.max(int(ladder) || TIERS.length, 2), 12)
  const out = []
  for (let i = 1; i <= size; i += 1) {
    const colorIndex = Math.min(7, Math.round(((i - 1) / (size - 1)) * 7))
    out.push({
      index: i,
      current: rank === i,
      reached: rank != null && i <= rank,
      colorClass: LADDER_CLASS[colorIndex],
    })
  }
  return out
}

// Chip ao vivo (rules_roll e o fim do turno) somado ao `rules` gravado da ação.
// O gravado, recarregado do servidor, vence chave a chave. null sem nenhum.
export function mergeTurnRules(chip, stored) {
  const live = chip && typeof chip === 'object' ? chip : null
  const saved = stored && typeof stored === 'object' ? stored : null
  if (!live) return saved
  if (!saved) return live
  return { ...live, ...saved }
}

// Rodada da mesa: um bloco por jogador, com o dado e os efeitos dele.
// `refused`: a regra da mesa barrou a ação (ex.: ataque a outro jogador).
export function actorView(actor) {
  if (!actor || typeof actor !== 'object') return null
  const name = text(actor.character, 60) || text(actor.username, 60)
  if (!name) return null
  return {
    username: text(actor.username, 60),
    name,
    outcome: outcomeView(actor.outcome),
    effects: (Array.isArray(actor.effects) ? actor.effects : []).map(effectView).filter(Boolean),
    refused: text(actor.refused, 200),
  }
}

// Visão do cartão do turno. null quando não há desfecho nem efeitos. Numa
// rodada da mesa (`rules.actors`), `actors` traz um bloco por jogador.
export function presentTurn(rules) {
  if (!rules || typeof rules !== 'object') return null
  const outcome = outcomeView(rules.outcome)
  const effects = (Array.isArray(rules.effects) ? rules.effects : [])
    .map(effectView)
    .filter(Boolean)
  const actors = (Array.isArray(rules.actors) ? rules.actors : []).map(actorView).filter(Boolean)
  if (!outcome && effects.length === 0 && actors.length === 0) return null
  const turn = int(rules.turn)
  const view = { turn: turn != null && turn > 0 ? turn : null, outcome, effects }
  if (actors.length > 0) view.actors = actors
  return view
}

function ratio(value, max) {
  const v = Number(value)
  const m = Number(max)
  if (!Number.isFinite(v) || !Number.isFinite(m) || m <= 0) return null
  return Math.min(Math.max(v / m, 0), 1)
}

// hud.clock -> {label: '20h · chuva', full: 'Dia 3 · 20:15 · chuva', ...} ou null.
function clockView(clock) {
  if (!clock || typeof clock !== 'object' || Array.isArray(clock)) return null
  const label = environmentLabel(clock)
  if (!label) return null
  const day = int(clock.day)
  return {
    label,
    full: clockLabel(clock) || label,
    day: day != null && day > 0 ? day : null,
    weekday: text(clock.weekday, 20),
    season: text(clock.season, 20),
  }
}

// hud.body -> bodyGlance ou null quando não há nada a mostrar.
function bodyView(body) {
  if (!body || typeof body !== 'object') return null
  const view = bodyGlance(body)
  return view.chips.length || view.warnings.length || view.nature ? view : null
}

// Dica do rosto na barra da cena: "Tomás (recua) · ressentimento forte por você".
export function faceHint(npc) {
  if (!npc || typeof npc !== 'object') return ''
  const title = text(npc.title, 60)
  const stance = text(npc.stance, 40)
  const head = stance ? `${title} (${stance})`.trim() : title
  return [head, text(npc.feeling, 80)].filter(Boolean).join(' · ')
}

// hud.ended -> {result, name, narrated}; false sem fim. Backend antigo sem
// `narrated` (ou com `ended: true`) cai no padrão: não narrado.
function endedView(ended) {
  if (ended == null || ended === false) return false
  const row = typeof ended === 'object' && !Array.isArray(ended) ? ended : {}
  return {
    result: typeof row.result === 'string' ? row.result : '',
    name: text(row.name, 40),
    narrated: row.narrated === true,
  }
}

export const ADVENTURE_ENDED_TEXT = 'A aventura terminou. O dono pode reabri-la no Diário.'

// O turno que narrou o fim já passou: nada de ação nem Continuar até o dono reabrir.
export function adventureClosed(hud) {
  return Boolean(hud && typeof hud === 'object' && hud.ended && hud.ended.narrated === true)
}

// Selo da barra da cena quando a aventura acabou. null sem fim.
export function endedSeal(view) {
  const ended = view && typeof view === 'object' ? view.ended : null
  if (!ended) return null
  if (ended.result === 'lose' && view.dead) return { label: 'Derrota: você morreu', result: 'lose' }
  return { label: ended.name ? `Fim: ${ended.name}` : 'Fim', result: ended.result }
}

// "20h · chuva" no topo: o relógio da HUD (relido a cada mudança do motor)
// vence o ambiente da cena, que só muda com a narração.
export function hudWhen(view, sceneEnvironment) {
  return view?.clock?.label || environmentLabel(sceneEnvironment) || ''
}

// Barra da cena a partir de /sim/hud. null sem motor.
export function presentHud(hud) {
  if (!hud || typeof hud !== 'object' || hud.engine !== true) return null
  const actor = hud.actor && typeof hud.actor === 'object' ? hud.actor : null
  const turn = int(hud.turn)
  const out = {
    turn: turn != null && turn > 0 ? turn : null,
    here: text(hud.here?.title, 60),
    region: text(hud.here?.region, 60),
    hp: null,
    level: null,
    gold: null,
    quest: null,
    questsOpen: int(hud.quests_open) || 0,
    foes: [],
    ended: endedView(hud.ended),
    dead: Boolean(actor && actor.dead === true),
    clock: clockView(hud.clock),
    body: bodyView(hud.body),
  }
  if (actor) {
    const hp = int(actor.hp)
    const hpMax = int(actor.hp_max)
    if (hp != null) {
      const pct = ratio(hp, hpMax)
      out.hp = { value: hp, max: hpMax, pct, low: pct != null && pct <= 0.25, down: Boolean(actor.down) }
      const vital = vitalView(actor)
      out.hp.stateLabel = vital?.label || ''
      out.hp.stateHint = vital?.hint || ''
    }
    const level = int(actor.level)
    if (level != null) {
      const xp = int(actor.xp)
      const next = int(actor.next_xp)
      out.level = { value: level, xp, next, pct: ratio(xp, next), title: text(actor.title, 40) }
    }
    const gold = int(actor.gold)
    if (gold != null) out.gold = { value: gold, currency: text(actor.currency, 20) || 'Ouro' }
  }
  const quest = hud.quest && typeof hud.quest === 'object' ? hud.quest : null
  const questTitle = text(quest?.title, 60)
  if (questTitle) {
    const value = int(quest.progress?.value)
    const target = int(quest.progress?.target)
    out.quest = {
      title: questTitle,
      status: typeof quest.status === 'string' ? quest.status : '',
      progress: value != null && target != null && target > 0 ? `${value}/${target}` : '',
    }
  }
  out.foes = (Array.isArray(hud.foes) ? hud.foes : [])
    .map((foe) => text(foe?.name, 40))
    .filter(Boolean)
    .slice(0, 4)
  return out
}
