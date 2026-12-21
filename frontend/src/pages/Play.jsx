import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, Suspense, lazy } from 'react'
import { createLiveNarrator, markLiveAction } from '../liveNarration.js'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, API_BASE } from '../api.js'
import { getToken } from '../auth.js'
import { streamGeneration } from '../sse.js'
import { useToast } from '../components/Toast.jsx'
import Modal from '../components/Modal.jsx'
import { Field, btnPrimary, btnSecondary, inputCls } from '../components/modalUi.jsx'
import FeedItem from '../components/FeedItem.jsx'
import { MenuUnreadDot, NotificationsIcon, NotificationsMenuLabel, openNotifications } from '../components/NotificationBell.jsx'
import TurnBeat from '../components/TurnBeat.jsx'
import {
  adjudicationMode,
  beatsFromActions,
  dropBeats,
  mergeBeat,
  presentAdjudication,
  spotlightIds,
  storeBeat,
  visualHints,
} from '../components/adjudicationView.js'
import InputBar from '../components/InputBar.jsx'
import ShareModal from '../components/ShareModal.jsx'
import PublicationModal from '../components/PublicationModal.jsx'
import ModsModal from '../components/ModsModal.jsx'
import DmTray from '../components/DmTray.jsx'
import CoopPanel, { useCoopTable } from '../components/CoopTable.jsx'
import { useTableNotifications } from '../hooks/useTableNotifications.js'
import { canUndoAtTable, shouldAutoResolve } from '../components/coopTable.js'
import CharacterModal from '../components/CharacterModal.jsx'
import RedoButton from '../components/RedoButton.jsx'
import GamePanel from '../components/GamePanel.jsx'
import Drawer, { InspectorPane } from '../components/Drawer.jsx'
import SceneBackdrop from '../components/SceneBackdrop.jsx'
import './Play.css'
import AdventureJobs from '../components/AdventureJobs.jsx'
import GenerationPreferences from '../components/GenerationPreferences.jsx'
import LiveFeed from '../components/LiveFeed.jsx'
import MiniHud from '../components/MiniHud.jsx'
import LevelUpCard from '../components/LevelUpCard.jsx'
import useLevelUp from '../hooks/useLevelUp.js'
import TurnResultCard from '../components/TurnResultCard.jsx'
import SceneConversation from '../components/SceneConversation.jsx'
import { castCardAction } from '../components/sceneTalk.js'
import { copyPlayPath, friendlyTurnError, turnErrorKind } from '../components/playMessages.js'
import { duplicateAdventure } from '../api/portability.js'
import SceneSoundtrack, { useSceneTheme } from '../components/soundtrack/SceneSoundtrack.jsx'
import { talkKey, talkTargets } from '../components/feedTalk.js'
import RecapCard, { useRecap } from '../components/RecapCard.jsx'
import {
  IDEAS_FAILED_TEXT, NO_IDEAS_TEXT, choiceFill, choiceTypeLabel, usableChoices,
} from '../components/composerView.js'
import {
  ADVENTURE_ENDED_TEXT, adventureClosed, mergeTurnRules, presentTurn,
} from '../components/turnResultView.js'
import useSimHud from '../hooks/useSimHud.js'
import WorldMap from '../components/WorldMap.jsx'
import { travelBlocker, travelRequest } from '../components/worldMapView.js'
import { novelActBlocker, takeStartView } from '../components/novelPlay.js'
import { requestTravelIntent, travelTurnPath } from '../api/worldMap.js'
import ReaderPreferencesModal from '../components/ReaderPreferencesModal.jsx'
import { useTheme } from '../themeContext.jsx'
import { useDialog } from '../hooks/useDialog'
import { bySeq, playerDisplayText } from '../utils.js'
import { loosenProse } from '../prose.js'
import {
  ArrowLeft,
  RotateCcw,
  Undo2,
  Play as PlayIcon,
  Square,
  LoaderCircle,
  Image as ImageIcon,
  BookOpen,
  PanelRight,
  PanelRightClose,
  Settings as SettingsIcon,
  Sliders,
  ChevronRight,
  X,
  MoreHorizontal,
  CopyPlus,
  Music,
  Activity,
  SlidersHorizontal,
  Users,
  Upload,
  Puzzle,
  Type,
  HelpCircle,
  Paintbrush,
  Pencil,
} from 'lucide-react'

// Dock de retratos 2D, carregado sob demanda.
const ChatAvatarDock = lazy(() => import('../components/avatar/ChatAvatarDock.jsx'))
// Leitura cinematográfica (replay da visual novel) por cima da partida.
const VisualNovelView = lazy(() => import('./VisualNovel.jsx').then((m) => ({ default: m.VisualNovelView })))

function unwrapCharacter(res) {
  if (!res || typeof res !== 'object') return null
  if ('card' in res) return res.card || null
  if (res.id || res.title || res.sheet) return res
  return null
}

function isCharacterRequired(err, meta) {
  const code = meta?.code || err?.code || ''
  const status = meta?.status ?? err?.status
  if (code === 'character_required' || status === 428) return true
  const msg = typeof err === 'string' ? err : (err?.message || '')
  return /character_required/i.test(msg) || /\(428\)/.test(msg)
}

function isPlayerAction(action) {
  return action?.type === 'do' || action?.type === 'say' || action?.type === 'story'
}


function lastMatchingAction(list, predicate) {
  if (!Array.isArray(list)) return null
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (predicate(list[i])) return list[i]
  }
  return null
}
function reconcileActions(current, incoming, baseline, removeMissing = false) {
  const indices = new Map()
  const incomingIndices = new Map()
  const baselineIndices = new Map()
  const idKey = (action) => action.id == null ? null : `id:${typeof action.id}:${action.id}`
  const seqKey = (action) => action.seq == null ? null : `seq:${typeof action.seq}:${action.seq}`
  const register = (map, action, index) => {
    const byId = idKey(action)
    const bySequence = seqKey(action)
    if (byId) map.set(byId, index)
    if (bySequence) map.set(bySequence, index)
  }
  const find = (map, action) => {
    const byId = idKey(action)
    if (byId && map.has(byId)) return map.get(byId)
    const bySequence = seqKey(action)
    return bySequence && map.has(bySequence) ? map.get(bySequence) : -1
  }
  incoming.forEach((action, index) => register(incomingIndices, action, index))
  baseline.forEach((action, index) => register(baselineIndices, action, index))
  const out = current.filter((action) => {
    if (!removeMissing) return true
    const baselineIndex = find(baselineIndices, action)
    if (baselineIndex < 0 || action !== baseline[baselineIndex]) return true
    return find(incomingIndices, action) >= 0
  })
  out.forEach((action, index) => register(indices, action, index))
  for (const action of incoming) {
    const index = find(indices, action)
    if (index < 0) {
      register(indices, action, out.length)
      out.push(action)
      continue
    }
    const baselineIndex = find(baselineIndices, out[index])
    // Só o snapshot substitui uma ação que não mudou desde o início do GET.
    if (baselineIndex >= 0 && out[index] === baseline[baselineIndex]) {
      out[index] = action
      register(indices, action, index)
    }
  }
  return out.sort(bySeq)
}
function lastPlayerAction(list) {
  if (!Array.isArray(list)) return null
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (isPlayerAction(list[i])) return list[i]
  }
  return null
}

function newestSince(list, baselineId, localOnly, me) {
  if (!Array.isArray(list)) return null
  const mine = (me || '').trim()
  for (let i = list.length - 1; i >= 0; i -= 1) {
    const action = list[i]
    if (!isPlayerAction(action) || action.id == null) continue
    if (baselineId != null && String(action.id) === String(baselineId)) return null
    if (localOnly) {
      const actor = (action.actor || '').trim()
      if (actor && mine && actor !== mine) continue
    }
    return action
  }
  return null
}

function blockerText(item) {
  if (typeof item === 'string') return item.trim()
  if (typeof item === 'number' && Number.isFinite(item)) return String(item)
  if (item && typeof item === 'object') {
    const text = item.text ?? item.reason ?? item.message ?? ''
    return String(text).trim()
  }
  return ''
}

function normalizeActionCheck(data) {
  if (!data || typeof data !== 'object') return null
  const raw = data.action_check && typeof data.action_check === 'object'
    ? data.action_check
    : (typeof data.possible === 'boolean' || Array.isArray(data.blockers) ? data : null)
  if (!raw) return null
  const blockers = Array.isArray(raw.blockers) ? raw.blockers.map(blockerText).filter(Boolean) : []
  return {
    possible: raw.possible === true,
    blockers,
    risks: Array.isArray(raw.risks) ? raw.risks : [],
    notes: typeof raw.notes === 'string' ? raw.notes : '',
  }
}

function changeLabel(change) {
  const who = change?.who || ''
  const what = change?.what || ''
  return `${who} ${what} ${change?.from}→${change?.to}`.trim()
}

const INTENT_LABELS = {
  attack: 'Ataque',
  skill: 'Perícia',
  save: 'Salvaguarda',
  use_item: 'Uso de item',
  buy: 'Compra',
  take: 'Pegar',
  rest: 'Descanso',
  none: 'Nenhuma',
}

const FLAG_LABELS = {
  impersonation: 'escreveu pelo jogador',
  mechanics_leak: 'vazou a rolagem',
  language: 'respondeu em inglês',
  compliance: 'obedeceu no lugar de recusar',
}

function rulesNoteParts(rules, flags) {
  const steps = Array.isArray(rules?.steps) ? rules.steps : []
  const changes = Array.isArray(rules?.changes) ? rules.changes : []
  const reactions = Array.isArray(rules?.time?.reactions)
    ? rules.time.reactions.filter((line) => typeof line === 'string' && line.trim())
    : []
  const kind = rules?.intent?.kind
  const outcome = rules?.outcome && typeof rules.outcome.name === 'string' ? rules.outcome : null
  const notes = Array.isArray(rules?.notes)
    ? rules.notes.filter((line) => typeof line === 'string' && line.trim())
    : []
  const quality = (Array.isArray(flags) ? flags : (rules?.quality_flags || []))
    .map((flag) => FLAG_LABELS[flag] || flag)
    .filter(Boolean)
  const showKind = Boolean(kind && kind !== 'none')
  return { steps, changes, reactions, kind, outcome, notes, quality, showKind }
}

// Há algo para mostrar no detalhe além do desfecho (que o cartão já mostra)?
function rulesHaveDetails(rules, flags) {
  const p = rulesNoteParts(rules, flags)
  return p.steps.length > 0 || p.changes.length > 0 || p.reactions.length > 0
    || p.showKind || p.quality.length > 0 || p.notes.length > 0
}

function RulesNote({ rules, flags, embedded = false }) {
  const {
    steps, changes, reactions, kind, outcome: rawOutcome, notes, quality, showKind,
  } = rulesNoteParts(rules, flags)
  // No cartão do turno o desfecho já aparece no selo.
  const outcome = embedded ? null : rawOutcome
  if (
    steps.length === 0 && changes.length === 0 && reactions.length === 0
    && !showKind && quality.length === 0 && !outcome && notes.length === 0
  ) return null
  return (
    <div className={`flex max-w-full flex-col gap-1 text-[11px] leading-snug ${embedded ? '' : 'mt-1 px-4'}`}>
      {!embedded && (
        <p className="font-semibold uppercase tracking-wide text-muted">Resolução do sistema</p>
      )}
      {showKind && (
        <p className="text-[11px] text-muted">{INTENT_LABELS[kind] || kind}</p>
      )}
      {steps.map((step, i) => (
        <p key={i} className="break-words text-info">
          {step?.label ? <span className="font-semibold">{step.label}. </span> : null}
          {step?.text || ''}
        </p>
      ))}
      {outcome && (
        <p className={`font-semibold ${outcome.success ? 'text-info' : 'text-warn-200'}`}>
          Desfecho: {outcome.name}
        </p>
      )}
      {changes.length > 0 && (
        <p className="break-words text-secondary">{changes.map(changeLabel).join('; ')}</p>
      )}
      {notes.map((line, i) => (
        <p key={`n${i}`} className="break-words text-secondary">{line}</p>
      ))}
      {reactions.length > 0 && (
        <p className="break-words text-warn-200">
          <span className="font-semibold">Consequências: </span>
          {reactions.join(' ')}
        </p>
      )}
      {quality.length > 0 && (
        <p className="break-words text-warn-200">O narrador desviou da regra: {quality.join(', ')}</p>
      )}
    </div>
  )
}

function ActionCheckNote({ check }) {
  if (!check) return null
  const line = check.possible
    ? (check.consequence || '').trim()
    : ((Array.isArray(check.blockers) ? check.blockers[0] : '') || '').trim()
  if (!line) return null
  return (
    <p className={`mt-1 px-4 text-[11px] leading-snug ${check.possible ? 'text-secondary' : 'text-warn-200/95'}`}>
      {line}
    </p>
  )
}

const FEED_PAGE_SIZE = 100

const TURN_PHASE_LABELS = {
  intent: 'Interpretando ação',
  action_check: 'Checando regras',
  npc_gate: 'Consultando o mundo',
  narrative_wait: 'Preparando narrativa',
  narrative_ttft: 'Preparando narrativa',
  correction: 'Revisando narração',
}

function knownTurnPhase(phase) {
  return Object.prototype.hasOwnProperty.call(TURN_PHASE_LABELS, phase)
}

function reduceTurnPhases(phases, data) {
  const phase = typeof data?.phase === 'string' ? data.phase : ''
  if (!knownTurnPhase(phase)) return phases
  if (data.state === 'start') {
    if (phases.includes(phase)) return phases
    return [...phases, phase]
  }
  if (data.state === 'end') {
    // O fim do TTFT chega antes do token; o rótulo fica até ele.
    if (phase === 'narrative_ttft') return phases
    if (!phases.includes(phase)) return phases
    return phases.filter((item) => item !== phase)
  }
  return phases
}

function turnPhaseLabel(phases) {
  for (let i = phases.length - 1; i >= 0; i -= 1) {
    const label = TURN_PHASE_LABELS[phases[i]]
    if (label) return label
  }
  return ''
}

// Item do menu ⋯ da partida.
function MenuItem({ icon: Icon, children, onClick, to, disabled = false, className = '' }) {
  const cls = `flex min-h-11 w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm text-secondary transition hover:bg-elevated hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 ${className}`
  const body = (
    <>
      <Icon className="h-4 w-4 shrink-0 text-accent-pri" aria-hidden="true" />
      <span className="min-w-0 truncate">{children}</span>
    </>
  )
  if (to) return <Link to={to} role="menuitem" onClick={onClick} className={cls}>{body}</Link>
  return <button type="button" role="menuitem" onClick={onClick} disabled={disabled} className={cls}>{body}</button>
}

const StoryFeedItem = memo(function StoryFeedItem({
  action, check, rules, beat, onEdit, disabled, isLatest, adventureId, speakers,
  talkCards, onTalk,
}) {
  const turnView = useMemo(
    () => (isPlayerAction(action) ? presentTurn(rules) : null),
    [action, rules],
  )
  return (
    <div className="min-w-0">
      {beat ? <TurnBeat beat={beat} /> : null}
      <FeedItem
        action={action}
        onEdit={onEdit}
        disabled={disabled}
        isLatest={isLatest}
        adventureId={adventureId}
        speakers={speakers}
        talkCards={talkCards}
        onTalk={onTalk}
      />
      {isPlayerAction(action) && check && <ActionCheckNote check={check} />}
      {isPlayerAction(action) && (rules || (action.quality_flags || []).length > 0) && (
        turnView ? (
          <TurnResultCard view={turnView}>
            {rulesHaveDetails(rules, action.quality_flags)
              ? <RulesNote rules={rules} flags={action.quality_flags} embedded />
              : null}
          </TurnResultCard>
        ) : (
          <RulesNote rules={rules} flags={action.quality_flags} />
        )
      )}
    </div>
  )
})

export default function Play() {
  const { id } = useParams()
  const navigate = useNavigate()
  const toast = useToast()
  const { readerPrefs, theme } = useTheme()

  const [adventure, setAdventure] = useState(null)
  const [actions, setActions] = useState(null)
  const [visibleCount, setVisibleCount] = useState(FEED_PAGE_SIZE)
  const [playerCard, setPlayerCard] = useState(null)
  const [sceneInfo, setSceneInfo] = useState(null)
  const [error, setError] = useState(null)
  const [gen, setGen] = useState(null) // { kind: 'action'|'continue'|'retry', text }
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [prefsOpen, setPrefsOpen] = useState(false)
  const [feedOpen, setFeedOpen] = useState(false)
  const menuButtonRef = useRef(null)
  const [editing, setEditing] = useState(null)
  const [seeing, setSeeing] = useState(false)
  const [seeOpen, setSeeOpen] = useState(false)
  const [seePrompt, setSeePrompt] = useState('')
  const [seeVariation, setSeeVariation] = useState(0)
  const [choices, setChoices] = useState([])
  // Sugestões pedidas pelo botão "ideias": aparecem mesmo com texto no campo.
  const [ideasBusy, setIdeasBusy] = useState(false)
  const [ideasPinned, setIdeasPinned] = useState(false)
  const [duplicating, setDuplicating] = useState(false)
  const [webSources, setWebSources] = useState([])
  const [inputDirty, setInputDirty] = useState(false)
  const [dockRefresh, setDockRefresh] = useState(0)

  // 2-Pane Desktop Layout & Inspector State
  // Fechado de início (a história ocupa a tela); lembra a escolha neste navegador.
  const [isInspectorDocked, setIsInspectorDocked] = useState(() => {
    try { return localStorage.getItem('aidl_inspector_docked') === '1' } catch { return false }
  })
  useEffect(() => {
    try { localStorage.setItem('aidl_inspector_docked', isInspectorDocked ? '1' : '0') } catch { /* sem storage */ }
  }, [isInspectorDocked])
  const [isWide, setIsWide] = useState(() => {
    return typeof window !== 'undefined' && window.innerWidth >= 1024
  })
  const [inspectorTab, setInspectorTab] = useState('cards')
  const [showReaderModal, setShowReaderModal] = useState(false)

  // Dynamic game controls
  const [uiProfile, setUiProfile] = useState(undefined)
  const [uiState, setUiState] = useState({})
  const [panelOpen, setPanelOpen] = useState(false)
  const [regeneratingProfile, setRegeneratingProfile] = useState(false)
  const [inject, setInject] = useState(null)
  const [session, setSession] = useState(null)
  const [shareOpen, setShareOpen] = useState(false)
  const [publishOpen, setPublishOpen] = useState(false)
  const [modsOpen, setModsOpen] = useState(false)
  const [live, setLive] = useState('')
  const [characterOpen, setCharacterOpen] = useState(false)
  const [characterCard, setCharacterCard] = useState(null)
  const [characterLoading, setCharacterLoading] = useState(false)
  const [needsCharacter, setNeedsCharacter] = useState(false)
  const [intents, setIntents] = useState([])
  const [actionChecks, setActionChecks] = useState({})
  const [rulesChips, setRulesChips] = useState({})
  const [liveBeat, setLiveBeat] = useState(null)
  const [beatsBySeq, setBeatsBySeq] = useState({})
  const [simVersion, setSimVersion] = useState(0)
  const [pendingCheck, setPendingCheck] = useState(null)
  const [mapOpen, setMapOpen] = useState(false)
  // Conversa aberta pelo retrato da cena (card do NPC) e o replay por cima do jogo.
  const [talkCard, setTalkCard] = useState(null)
  const [askOpen, setAskOpen] = useState(false)
  const [novelOpen, setNovelOpen] = useState(false)
  const focusComposerRef = useRef(false)
  const closeMap = useCallback(() => setMapOpen(false), [])
  const mapDialogRef = useDialog(mapOpen, closeMap)
  // Menu "Mais ações" e painel de controles: Esc fecha, Tab fica dentro, o foco volta ao botão.
  const menuDialogRef = useDialog(mobileMenuOpen, () => setMobileMenuOpen(false))
  // O cabeçalho tem backdrop-blur, que prende o "fixed" do fundo do menu dentro
  // dele: o toque fora do cabeçalho é ouvido aqui.
  useEffect(() => {
    if (!mobileMenuOpen) return undefined
    const onDown = (event) => {
      if (!menuDialogRef.current?.contains(event.target)) setMobileMenuOpen(false)
    }
    document.addEventListener('pointerdown', onDown)
    return () => document.removeEventListener('pointerdown', onDown)
  }, [mobileMenuOpen, menuDialogRef])
  const panelDialogRef = useDialog(panelOpen && !isInspectorDocked, () => setPanelOpen(false))

  const abortRef = useRef(null)
  const seenIdsRef = useRef(new Set())
  const readyRef = useRef(false)
  const genRef = useRef(null)
  const liveBeatRef = useRef(null)
  const streamMetaRef = useRef({ type: '' })
  liveBeatRef.current = liveBeat
  const openCharacterRef = useRef(() => {})
  const currentUserRef = useRef('')
  const isDmRef = useRef(false)
  const seeJobRef = useRef(null)
  const feedRef = useRef(null)
  const nearBottomRef = useRef(true)
  const feedSizeRef = useRef(null)
  const newBlockIdRef = useRef(null)
  const initialScrollDone = useRef(false)
  const pendingPrependRef = useRef(null)
  const adventureRequestRef = useRef(0)
  const actionsRef = useRef(null)
  const generationPrefsRef = useRef({})
  // Narração ao vivo do turno em curso (voz enquanto o texto chega).
  const liveNarratorRef = useRef(null)
  const actionChecksRef = useRef({})
  const awaitingCheckRef = useRef(false)
  const awaitingBaselineRef = useRef(null)
  const livePlayerIdsRef = useRef(new Set())
  const sentTextRef = useRef('')
  const turnPhasesRef = useRef([])
  const narratingRef = useRef(false)
  const generating = gen !== null
  const coop = useCoopTable(id, { enabled: !!id, turnUser: adventure?.turn_user || '' })
  useTableNotifications({ adventureId: id, view: coop.view, chat: coop.chat, turnUser: adventure?.turn_user, name: adventure?.title })
  const currentUser = session?.user || ''
  genRef.current = gen
  currentUserRef.current = currentUser
  actionsRef.current = actions
  generationPrefsRef.current = adventure?.ui_state?._generation || {}
  actionChecksRef.current = actionChecks
  const feedMounted = !!adventure && actions !== null
  const visibleStart = Math.max(0, (actions?.length ?? 0) - visibleCount)
  const visibleActions = useMemo(
    () => (actions ?? []).slice(visibleStart),
    [actions, visibleStart],
  )
  // Cartão do turno: chip ao vivo somado ao `rules` gravado (que vence).
  // Memo: o feed não re-renderiza a cada token da narração.
  const feedRules = useMemo(() => {
    const out = {}
    for (const action of visibleActions) {
      if (action?.id == null) continue
      const merged = mergeTurnRules(rulesChips[String(action.id)], action.rules)
      if (merged) out[String(action.id)] = merged
    }
    return out
  }, [visibleActions, rulesChips])
  const isDm = !!(
    session?.admin
    || !adventure?.owner
    || currentUser === adventure.owner
  )
  const dmMode = !!adventure?.dm_mode
  const queuesIntent = !!(dmMode && currentUser && !isDm)
  isDmRef.current = isDm
  const turnBlocked = !!(
    adventure?.turn_mode
    && !(dmMode && isDm)
    && currentUser !== (adventure?.turn_user || '')
  )
  const actionLocked = queuesIntent || coop.active ? false : turnBlocked

  useEffect(() => {
    if (!id || !dmMode) {
      setIntents([])
      return undefined
    }
    let cancelled = false
    api.listIntents(id, 'pending')
      .then((res) => {
        if (!cancelled) setIntents(Array.isArray(res?.intents) ? res.intents : [])
      })
      .catch(() => {
        if (!cancelled) setIntents([])
      })
    return () => { cancelled = true }
  }, [id, dmMode, currentUser])

  // Width only. Hiding the dock is the user's choice and must survive a resize.
  useEffect(() => {
    const handleResize = () => {
      setIsWide(window.innerWidth >= 1024)
    }
    window.addEventListener('resize', handleResize)
    return () => window.removeEventListener('resize', handleResize)
  }, [])

  const refreshPlayer = useCallback(() => {
    api.getCharacter(id)
      .then((res) => setPlayerCard(unwrapCharacter(res)))
      .catch(() => {})
  }, [id])

  // Load adventure state
  const load = useCallback(async () => {
    const requestId = ++adventureRequestRef.current
    setError(null)
    readyRef.current = false
    try {
      const st = await api.getAdventure(id)
      if (requestId !== adventureRequestRef.current) return
      const list = [...(st.actions ?? [])].sort(bySeq)
      seenIdsRef.current = new Set(list.map((a) => a.id).filter((x) => x != null))
      livePlayerIdsRef.current = new Set()
      awaitingCheckRef.current = false
      awaitingBaselineRef.current = null
      setActionChecks({})
      setPendingCheck(null)
      setAdventure(st)
      setActions(list)
      setBeatsBySeq(beatsFromActions(list))
      liveBeatRef.current = null
      setLiveBeat(null)
      setUiProfile(st.ui_profile ?? null)
      setUiState(st.ui_state ?? {})
      setLive('')
      readyRef.current = true
      // Mundo com start_view 'cena': a aventura nova abre na cena.
      if (takeStartView(st, list)) setNovelOpen(true)
    } catch (e) {
      if (requestId !== adventureRequestRef.current) return
      setError(e)
      setAdventure(null)
      setActions([])
      seenIdsRef.current = new Set()
      readyRef.current = false
    }
  }, [id])

  // Mesmo GET do load, sem derrubar o stream local nem os checks.
  const refreshAdventure = useCallback((opts) => {
    const replaceActions = !opts || opts.replaceActions !== false
    const forceActions = !!opts?.forceActions
    const requestId = ++adventureRequestRef.current
    const baseline = actionsRef.current ?? []
    return api.getAdventure(id).then((st) => {
      if (requestId !== adventureRequestRef.current) return null
      setAdventure((prev) => (prev ? { ...prev, ...st } : st))
      if (!replaceActions) return st
      if (genRef.current && !forceActions) return st
      const list = [...(st.actions ?? [])].sort(bySeq)
      const restored = beatsFromActions(list)
      setBeatsBySeq((prev) => Object.entries(restored).reduce(
        (next, [seq, beat]) => storeBeat(next, seq, beat), prev,
      ))
      setActions((prev) => {
        const next = reconcileActions(prev ?? [], list, baseline, forceActions)
        seenIdsRef.current = new Set(next.map((a) => a.id).filter((x) => x != null))
        return next
      })
      return st
    }).catch(() => null)
  }, [id])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    refreshPlayer()
  }, [refreshPlayer])
  useEffect(() => {
    seeJobRef.current = null
    setSeeing(false)
    setSeeVariation(0)
  }, [id])

  // Veredito da checagem de viabilidade. Vem pelo bus (outro jogador) ou pelo
  // stream da própria ação (evento "action_check", antes dos tokens).
  const handleCheckData = useCallback((data) => {
    const check = normalizeActionCheck(data)
    if (!check || !data || typeof data !== 'object') return
    const raw = data.action_check && typeof data.action_check === 'object' ? data.action_check : data
    const actionId = data.action_id ?? data.player_action_id ?? raw.action_id ?? raw.player_action_id ?? null
    const seq = data.seq ?? data.action_seq ?? raw.seq ?? raw.action_seq
    const list = actionsRef.current ?? []
    const bind = (id) => {
      if (id == null) return false
      awaitingCheckRef.current = false
      setPendingCheck(null)
      setActionChecks((prev) => ({ ...prev, [String(id)]: check }))
      return true
    }
    if (actionId != null) {
      bind(actionId)
      return
    }
    if (seq != null && seq !== '') {
      const found = list.find((a) => isPlayerAction(a) && String(a.seq) === String(seq))
      if (found?.id != null) {
        bind(found.id)
        return
      }
      setPendingCheck({ check, baselineId: null, seq, awaiting: awaitingCheckRef.current })
      return
    }
    if (awaitingCheckRef.current) {
      const own = newestSince(list, awaitingBaselineRef.current, true, currentUserRef.current)
      if (own && !actionChecksRef.current[String(own.id)]) {
        bind(own.id)
        return
      }
      setPendingCheck({
        check,
        baselineId: awaitingBaselineRef.current,
        seq: null,
        awaiting: true,
        local: true,
      })
      return
    }
    const last = lastPlayerAction(list)
    const already = last?.id != null && !!actionChecksRef.current[String(last.id)]
    if (last?.id != null && livePlayerIdsRef.current.has(last.id) && !already) {
      bind(last.id)
      return
    }
    setPendingCheck({
      check,
      baselineId: last?.id ?? null,
      seq: null,
      awaiting: true,
      local: false,
    })
  }, [])

  useEffect(() => {
    let cancelled = false
    api.checkAuth()
      .then((s) => { if (!cancelled) setSession(s) })
      .catch(() => { if (!cancelled) setSession(null) })
    return () => { cancelled = true }
  }, [])

  // Barramento SSE (turno, ação de outro jogador, tokens e narração final).
  // Sem close no erro: o EventSource reconecta sozinho e reenvia Last-Event-ID.
  useEffect(() => {
    const token = getToken()
    if (!id || !token) return undefined
    const es = new EventSource(
      `${API_BASE}/api/adventures/${id}/events?token=${encodeURIComponent(token)}`,
    )
    const parse = (ev) => {
      try {
        return JSON.parse(ev.data || 'null')
      } catch {
        return null
      }
    }
    const onTurn = (ev) => {
      const data = parse(ev)
      if (typeof data?.turn_user !== 'string') return
      setAdventure((prev) => (prev ? { ...prev, turn_user: data.turn_user } : prev))
    }
    const onPlayer = (ev) => {
      if (!readyRef.current) return
      const data = parse(ev)
      if (!data || typeof data !== 'object' || data.id == null) return
      fan('player_action', data, ev.lastEventId)
      const actor = typeof data.actor === 'string' ? data.actor : ''
      if (actor === currentUserRef.current) return
      if (seenIdsRef.current.has(data.id)) return
      seenIdsRef.current.add(data.id)
      if (isPlayerAction(data)) livePlayerIdsRef.current.add(data.id)
      setLive('')
      setActions((prev) => {
        const list = prev ?? []
        if (list.some((a) => a.id === data.id)) return list
        return [...list, data].sort(bySeq)
      })
    }
    const onToken = (ev) => {
      if (!readyRef.current || genRef.current) return
      const data = parse(ev)
      const tok = data && typeof data === 'object' && typeof data.token === 'string'
        ? data.token
        : ''
      if (!tok) return
      setLive((prev) => prev + tok)
    }
    const onAction = (ev) => {
      if (!readyRef.current) return
      const data = parse(ev)
      fan('action', data, ev.lastEventId)
      setLive('')
      if (genRef.current) return
      if (!data || typeof data !== 'object' || data.id == null) return
      if (seenIdsRef.current.has(data.id)) return
      seenIdsRef.current.add(data.id)
      if (isPlayerAction(data)) livePlayerIdsRef.current.add(data.id)
      if (data.type === 'continue' && data.seq != null && liveBeatRef.current) {
        const pending = liveBeatRef.current
        setBeatsBySeq((prev) => storeBeat(prev, data.seq, pending))
        liveBeatRef.current = null
        setLiveBeat(null)
      }
      setActions((prev) => {
        const list = prev ?? []
        if (list.some((a) => a.id === data.id)) return list
        if (data.seq != null) {
          const idx = list.findIndex((a) => a.seq === data.seq)
          if (idx >= 0) {
            const next = list.slice()
            next[idx] = data
            return next.sort(bySeq)
          }
        }
        return [...list, data].sort(bySeq)
      })
    }
    const onCheck = (ev) => {
      const data = parse(ev)
      handleCheckData(data)
    }
    const onAdjudication = (ev) => {
      if (genRef.current) return
      const view = presentAdjudication(parse(ev), { includeDeltas: false })
      if (!view) return
      const next = mergeBeat(liveBeatRef.current, view)
      liveBeatRef.current = next
      setLiveBeat(next)
      fan('adjudication', view, ev.lastEventId)
    }
    const fan = (type, data, lastEventId = '') => {
      window.dispatchEvent(new CustomEvent('aidungeon-live', {
        detail: { type, adventureId: id, data, lastEventId },
      }))
    }
    const onTurnDone = (ev) => {
      setLive('')
      // O turno mexeu no corpo, nos NPCs e talvez no fim: o Diário e a barra releem.
      setSimVersion((v) => v + 1)
      if (genRef.current) return
      // Turno de outro jogador: o `rules` recarregado da ação (com corpo e
      // morte) substitui o chip ao vivo do rules_roll, que chegou sem eles.
      const seq = Number(parse(ev)?.seq)
      refreshAdventure().then((st) => {
        const list = Array.isArray(st?.actions) ? st.actions : []
        const player = list
          .filter((a) => isPlayerAction(a) && (!Number.isFinite(seq) || Number(a.seq) < seq))
          .sort(bySeq)
          .pop()
        if (player?.id == null) return
        const key = String(player.id)
        setRulesChips((prev) => {
          if (!(key in prev)) return prev
          const next = { ...prev }
          delete next[key]
          return next
        })
      })
    }
    const onChoices = (ev) => {
      const data = parse(ev)
      setChoices(Array.isArray(data?.choices) ? data.choices : [])
    }
    const onChoicesFailed = () => {
      setChoices([])
    }
    const onPortrait = (ev) => {
      fan('portrait_ready', parse(ev), ev.lastEventId)
    }
    const onTurnaround = (ev) => {
      fan('turnaround_ready', parse(ev), ev.lastEventId)
    }
    const onJobChanged = (ev) => {
      fan('job_changed', parse(ev), ev.lastEventId)
      fan('job_progress', parse(ev), ev.lastEventId)
    }
    const onBackdrop = (ev) => {
      fan('backdrop_ready', parse(ev), ev.lastEventId)
    }
    const onClip = (ev) => {
      fan('clip_ready', parse(ev), ev.lastEventId)
    }
    const onSee = (ev) => {
      const data = parse(ev)
      if (!data?.job_id || !seeJobRef.current || String(data.job_id) === seeJobRef.current) {
        seeJobRef.current = null
        setSeeing(false)
      }
      const action = data?.image?.action
      if (!action || typeof action !== 'object' || action.id == null) {
        if (!genRef.current) refreshAdventure()
        return
      }
      if (seenIdsRef.current.has(action.id)) return
      seenIdsRef.current.add(action.id)
      setActions((prev) => {
        const list = prev ?? []
        if (list.some((a) => a.id === action.id)) return list
        return [...list, action].sort(bySeq)
      })
    }
    const onCardAssets = (ev) => {
      fan('card_assets_ready', parse(ev), ev.lastEventId)
    }
    const onCard = (ev) => {
      fan('card_changed', parse(ev), ev.lastEventId)
      if (!genRef.current) refreshAdventure()
    }
    const onCharacter = (ev) => {
      const data = parse(ev)
      if (!genRef.current) refreshAdventure()
      const username = typeof data?.username === 'string' ? data.username : ''
      if (!username || username !== currentUserRef.current) return
      api.getCharacter(id).then((res) => {
        const card = unwrapCharacter(res)
        setCharacterCard(card)
        if (card) setNeedsCharacter(false)
      }).catch(() => {})
    }
    const onAdventureUpdated = () => {
      refreshAdventure({ replaceActions: false })
    }
    const onUiChanged = (ev) => {
      const data = parse(ev)
      if (data?.ui_state && typeof data.ui_state === 'object') {
        setUiState(data.ui_state)
      }
      refreshPlayer()
    }
    const onUndo = () => {
      setChoices([])
      setWebSources([])
      setLive('')
      setPendingCheck(null)
      awaitingCheckRef.current = false
      refreshAdventure({ forceActions: true }).then((st) => {
        if (!st) return
        setUiProfile(st.ui_profile ?? null)
        setUiState(st.ui_state ?? {})
      })
      refreshPlayer()
    }
    const rememberIntent = (data) => {
      if (!data?.id) return
      const mine = isDmRef.current || data.username === currentUserRef.current
      if (!mine) return
      setIntents((prev) => (prev.some((item) => item.id === data.id) ? prev : [...prev, data]))
    }
    const onIntentPending = (ev) => rememberIntent(parse(ev))
    const onIntentClosed = (ev) => {
      const data = parse(ev)
      if (!data?.id) return
      setIntents((prev) => prev.filter((item) => item.id !== data.id))
    }
    const notifyCoop = () => window.dispatchEvent(new CustomEvent('aidl:coop-sync', { detail: id }))
    es.addEventListener('coop_changed', notifyCoop)
    es.addEventListener('coop_typing', (ev) => window.dispatchEvent(new CustomEvent('aidl:coop-typing', { detail: { id, ...parse(ev) } })))
    es.addEventListener('maintenance', (e) => window.dispatchEvent(new CustomEvent('aidl:maintenance', { detail: e.data })))
    es.addEventListener('ready', notifyCoop)
    es.addEventListener('intent_pending', onIntentPending)
    es.addEventListener('intent_approved', onIntentClosed)
    es.addEventListener('intent_rejected', onIntentClosed)
    es.addEventListener('turn_changed', onTurn)
    es.addEventListener('player_action', onPlayer)
    es.addEventListener('token', onToken)
    es.addEventListener('action', onAction)
    es.addEventListener('action_check', onCheck)
    es.addEventListener('adjudication', onAdjudication)
    es.addEventListener('turn_done', onTurnDone)
    es.addEventListener('choices_ready', onChoices)
    es.addEventListener('choices_failed', onChoicesFailed)
    es.addEventListener('portrait_ready', onPortrait)
    es.addEventListener('turnaround_ready', onTurnaround)
    es.addEventListener('backdrop_ready', onBackdrop)
    es.addEventListener('clip_ready', onClip)
    es.addEventListener('see_ready', onSee)
    es.addEventListener('card_assets_ready', onCardAssets)
    es.addEventListener('job_progress', onJobChanged)
    es.addEventListener('job_queued', onJobChanged)
    es.addEventListener('card_changed', onCard)
    es.addEventListener('character_changed', onCharacter)
    es.addEventListener('adventure_updated', onAdventureUpdated)
    es.addEventListener('ui_changed', onUiChanged)
    const onLifeTick = (ev) => {
      fan('life_tick_completed', parse(ev))
      setSimVersion((v) => v + 1)
    }
    const onResetRequired = (ev) => {
      fan('reset_required', parse(ev))
      refreshAdventure({ forceActions: true })
    }
    es.addEventListener('life_tick_completed', onLifeTick)
    es.addEventListener('reset_required', onResetRequired)
    const onSimChanged = () => {
      setSimVersion((v) => v + 1)
      if (!genRef.current) refreshAdventure({ replaceActions: false })
    }
    const onRulesRoll = (ev) => {
      const data = parse(ev)
      if (!data || data.action_id == null) return
      setRulesChips((prev) => ({ ...prev, [String(data.action_id)]: data }))
      setSimVersion((v) => v + 1)
    }
    es.addEventListener('undo', onUndo)
    es.addEventListener('redo', onUndo)
    es.addEventListener('sim_changed', onSimChanged)
    es.addEventListener('rules_roll', onRulesRoll)
    return () => {
      es.removeEventListener('turn_changed', onTurn)
      es.removeEventListener('player_action', onPlayer)
      es.removeEventListener('token', onToken)
      es.removeEventListener('action', onAction)
      es.removeEventListener('action_check', onCheck)
      es.removeEventListener('adjudication', onAdjudication)
      es.removeEventListener('turn_done', onTurnDone)
      es.removeEventListener('choices_ready', onChoices)
      es.removeEventListener('choices_failed', onChoicesFailed)
      es.removeEventListener('portrait_ready', onPortrait)
      es.removeEventListener('turnaround_ready', onTurnaround)
      es.removeEventListener('backdrop_ready', onBackdrop)
      es.removeEventListener('clip_ready', onClip)
      es.removeEventListener('see_ready', onSee)
      es.removeEventListener('job_progress', onJobChanged)
      es.removeEventListener('job_queued', onJobChanged)
      es.removeEventListener('card_assets_ready', onCardAssets)
      es.removeEventListener('card_changed', onCard)
      es.removeEventListener('character_changed', onCharacter)
      es.removeEventListener('adventure_updated', onAdventureUpdated)
      es.removeEventListener('ui_changed', onUiChanged)
      es.removeEventListener('undo', onUndo)
      es.removeEventListener('redo', onUndo)
      es.removeEventListener('life_tick_completed', onLifeTick)
      es.removeEventListener('reset_required', onResetRequired)
      es.removeEventListener('sim_changed', onSimChanged)
      es.removeEventListener('rules_roll', onRulesRoll)
      es.removeEventListener('intent_pending', onIntentPending)
      es.removeEventListener('intent_approved', onIntentClosed)
      es.removeEventListener('intent_rejected', onIntentClosed)
      es.close()
    }
  }, [id, handleCheckData, refreshAdventure, refreshPlayer])

  useEffect(() => {
    if (!pendingCheck || !Array.isArray(actions) || actions.length === 0) return
    let target = null
    if (pendingCheck.seq != null) {
      target = actions.find((a) => isPlayerAction(a) && String(a.seq) === String(pendingCheck.seq)) || null
    } else {
      target = newestSince(actions, pendingCheck.baselineId, !!pendingCheck.local, currentUserRef.current)
      if (!target?.id || !livePlayerIdsRef.current.has(target.id)) return
    }
    if (!target?.id) return
    const key = String(target.id)
    setActionChecks((prev) => (prev[key] ? prev : { ...prev, [key]: pendingCheck.check }))
    setPendingCheck(null)
    awaitingCheckRef.current = false
  }, [actions, pendingCheck])

  // Barra da cena: relê /sim/hud quando o motor muda (rules_roll, sim_changed)
  // ou quando o feed muda (fim do turno, desfazer, refazer, restaurar).
  const lastFeedAction = Array.isArray(actions) && actions.length > 0 ? actions[actions.length - 1] : null
  const hudTrigger = `${simVersion}|${Array.isArray(actions) ? actions.length : -1}|${lastFeedAction?.id ?? ''}|${lastFeedAction?.text?.length ?? 0}`
  const simHud = useSimHud(id, hudTrigger)
  const levelUp = useLevelUp(id, rulesChips, simHud)
  // Depois do turno que narrou o fim, nada de ação nem Continuar até o dono reabrir.
  const adventureOver = adventureClosed(simHud)
  // "Anteriormente…": resumo ao reabrir depois de horas ou de turnos perdidos.
  const recap = useRecap(id, adventure, actions)
  // Trilha: o tema segue a cena (combate, tipo de lugar) até o jogador escolher um.
  const sceneTheme = useSceneTheme(id, { hud: simHud, scene: sceneInfo })

  const openInspectorTab = useCallback((tab) => {
    setInspectorTab(tab)
    if (isWide) setIsInspectorDocked(true)
    else setDrawerOpen(true)
  }, [isWide])
  const openJournal = useCallback(() => openInspectorTab('sim'), [openInspectorTab])
  const openNpcs = useCallback(() => openInspectorTab('npcs'), [openInspectorTab])
  const openMap = useCallback(() => setMapOpen(true), [])
  const openNovel = useCallback(() => setNovelOpen(true), [])
  const closeNovel = useCallback(() => setNovelOpen(false), [])
  // "Agir nesta cena" no replay: fecha e põe o foco no compositor (depois que
  // o diálogo devolve o foco ao botão que o abriu).
  const actFromNovel = useCallback(() => {
    focusComposerRef.current = true
    setNovelOpen(false)
  }, [])
  const novelWasOpen = useRef(false)
  useEffect(() => {
    if (novelOpen) { novelWasOpen.current = true; return }
    if (!novelWasOpen.current) return
    novelWasOpen.current = false
    if (focusComposerRef.current) {
      focusComposerRef.current = false
      document.querySelector('textarea[data-composer="true"]')?.focus()
    } else if (document.activeElement === document.body) {
      // Aberto pelo menu ⋯ (que já sumiu): o foco vai para o atalho Cena.
      document.querySelector('button[aria-label^="Cena:"]')?.focus()
    }
  }, [novelOpen])
  useEffect(() => {
    setTalkCard(null)
    setAskOpen(false)
    setNovelOpen(false)
  }, [id])

  const openCharacter = useCallback(async () => {
    setCharacterOpen(true)
    setCharacterLoading(true)
    try {
      const res = await api.getCharacter(id)
      setCharacterCard(unwrapCharacter(res))
    } catch (e) {
      setCharacterCard(null)
      toast(e.message)
    } finally {
      setCharacterLoading(false)
    }
  }, [id, toast])
  openCharacterRef.current = openCharacter

  const promptCharacter = useCallback(() => {
    setNeedsCharacter(true)
    toast('Crie seu personagem para jogar')
    openCharacterRef.current()
  }, [toast])

  const applySharing = (dict) => {
    if (!dict || typeof dict !== 'object') return
    setAdventure((prev) => {
      if (!prev) return prev
      return {
        ...prev,
        ...(dict.owner != null ? { owner: dict.owner } : {}),
        ...('turn_mode' in dict ? { turn_mode: !!dict.turn_mode } : {}),
        ...('dm_mode' in dict ? { dm_mode: !!dict.dm_mode } : {}),
        ...(dict.turn_user != null ? { turn_user: dict.turn_user } : {}),
        ...(Array.isArray(dict.shares) ? { shares: dict.shares } : {}),
      }
    })
  }

  // AI-generated UI controls
  const profileRequestedRef = useRef(false)
  useEffect(() => {
    if (uiProfile !== null || profileRequestedRef.current) return
    profileRequestedRef.current = true
    api.generateUiProfile(id)
      .then((r) => {
        setUiProfile(r.profile ?? null)
        setUiState(r.state ?? {})
        if ((r.profile?.widgets ?? []).length > 0) setPanelOpen(true)
      })
      .catch(() => setUiProfile(null))
  }, [uiProfile, id])

  const regenerateProfile = useCallback(async () => {
    if (regeneratingProfile) return
    setRegeneratingProfile(true)
    try {
      const r = await api.generateUiProfile(id)
      setUiProfile(r.profile ?? null)
      setUiState(r.state ?? {})
      if ((r.profile?.widgets ?? []).length > 0) {
        setPanelOpen(true)
        toast('Controles do jogo redesenhados.', 'ok')
      } else {
        setPanelOpen(false)
        toast('A IA manteve só o texto — não precisou de mais controles.', 'ok')
      }
    } catch (e) {
      toast(e.message)
    } finally {
      setRegeneratingProfile(false)
    }
  }, [id, regeneratingProfile, toast])

  // Debounced UI state sync
  const uiStateTimerRef = useRef(null)
  const handleUiStateChange = useCallback((next) => {
    setUiState(next)
    clearTimeout(uiStateTimerRef.current)
    uiStateTimerRef.current = setTimeout(() => {
      api.putUiState(id, next).catch(() => {})
    }, 600)
  }, [id])
  useEffect(() => () => clearTimeout(uiStateTimerRef.current), [])

  const insertToInput = useCallback((text) => {
    setInject({ text, nonce: Date.now() })
  }, [])

  useEffect(() => () => {
    abortRef.current?.abort()
    liveNarratorRef.current?.stop()
  }, [])

  // Smart feed scroll
  useEffect(() => {
    initialScrollDone.current = false
    newBlockIdRef.current = null
    pendingPrependRef.current = null
    nearBottomRef.current = true
    setVisibleCount(FEED_PAGE_SIZE)
  }, [id])

  const onFeedScroll = useCallback(() => {
    const el = feedRef.current
    if (!el) return
    // A cena e as imagens podem redimensionar o feed antes de o navegador
    // entregar o scroll anterior. Aguarde o ResizeObserver nesse caso.
    const size = feedSizeRef.current
    if (size && nearBottomRef.current &&
        (size.viewport !== el.clientHeight || size.content !== el.firstElementChild?.offsetHeight)) return
    nearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120
  }, [])

  const loadEarlier = useCallback(() => {
    const el = feedRef.current
    if (!el) return
    pendingPrependRef.current = { height: el.scrollHeight, top: el.scrollTop }
    nearBottomRef.current = false
    const total = actionsRef.current?.length ?? 0
    setVisibleCount((count) => Math.min(total, count + FEED_PAGE_SIZE))
  }, [])

  useLayoutEffect(() => {
    const el = feedRef.current
    if (!el || actions === null) return
    const prepend = pendingPrependRef.current
    if (prepend) {
      pendingPrependRef.current = null
      el.scrollTop = Math.max(0, el.scrollHeight - prepend.height + prepend.top)
      return
    }
    if (!initialScrollDone.current) {
      initialScrollDone.current = true
      nearBottomRef.current = true
      el.scrollTop = el.scrollHeight
      return
    }
    if (newBlockIdRef.current) {
      const anchor = document.getElementById(`action-${newBlockIdRef.current}`)
      newBlockIdRef.current = null
      if (anchor && nearBottomRef.current) {
        const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
        anchor.scrollIntoView({ block: 'start', behavior: reduceMotion ? 'auto' : 'smooth' })
      }
      return
    }
    if (nearBottomRef.current) el.scrollTop = el.scrollHeight
  }, [actions, gen?.text, seeing, live, visibleCount])

  useLayoutEffect(() => {
    const el = feedRef.current
    const content = el?.firstElementChild
    if (!el || !content || typeof ResizeObserver === 'undefined') return undefined
    feedSizeRef.current = { viewport: el.clientHeight, content: content.offsetHeight }
    const observer = new ResizeObserver(() => {
      feedSizeRef.current = { viewport: el.clientHeight, content: content.offsetHeight }
      if (initialScrollDone.current && nearBottomRef.current && !pendingPrependRef.current) {
        el.scrollTop = el.scrollHeight
      }
    })
    observer.observe(el)
    observer.observe(content)
    return () => {
      observer.disconnect()
      feedSizeRef.current = null
    }
  }, [id, feedMounted])

  // SSE Stream runner
  const runStream = useCallback(
    (kind, path, body, applyDone, openStream) => {
      if (generating || needsCharacter) return
      const ctrl = new AbortController()
      abortRef.current = ctrl
      liveNarratorRef.current?.stop()
      liveNarratorRef.current = null
      // Com narração automática a voz começa na primeira frase, não no fim.
      const liveVoice = kind !== 'retry' && Boolean(generationPrefsRef.current.auto_narrate)
      const stopLive = () => {
        liveNarratorRef.current?.stop()
        liveNarratorRef.current = null
      }
      turnPhasesRef.current = []
      narratingRef.current = false
      const nextGen = { kind, text: '' }
      genRef.current = nextGen
      setGen(nextGen)
      setLive('')
      setChoices([])
      setIdeasPinned(false)
      setWebSources([])
      if (adjudicationMode(streamMetaRef.current.type) === 'ignore') {
        liveBeatRef.current = null
        setLiveBeat(null)
      }
      let refused = false
      // Falha depois de o servidor guardar a ação do jogador: resolve true
      // quando ela já está no feed (o compositor pode limpar o texto).
      let recorded = null
      const origin = streamMetaRef.current
      const sent = kind === 'action' ? (origin.text || '') : ''
      origin.text = ''
      const baselineId = awaitingBaselineRef.current
      const fail = (msg, meta) => {
        if (abortRef.current !== ctrl) return
        stopLive()
        turnPhasesRef.current = []
        narratingRef.current = false
        genRef.current = null
        setGen(null)
        setLive('')
        if (meta?.code === 'llm_cancelled') return
        if (meta?.code === 'not_your_turn' || meta?.code === 'intent_not_pending') {
          awaitingCheckRef.current = false
          setPendingCheck(null)
        }
        if (isCharacterRequired(msg, meta)) {
          promptCharacter()
          return
        }
        const text = typeof msg === 'string' && msg ? msg : (msg?.message || 'A geração falhou')
        if (meta?.code === 'rules_refused') {
          toast(text)
          return
        }
        if (meta?.code === 'adventure_ended') {
          // A barra relê o fim e trava o compositor.
          setSimVersion((v) => v + 1)
        }
        // Narrador ocupado ou fora do ar: aviso em português. O servidor guarda
        // a ação do jogador mesmo sem narração; o feed é relido para saber se o
        // texto fica no campo (nada gravado) ou já virou ação (falta Continuar).
        const announce = (kept) => {
          const friendly = friendlyTurnError(text, meta, { hasText: Boolean(sent), recorded: kept })
          if (friendly.keepText && !origin.fromComposer) {
            setInject({ text: sent, type: origin.type, nonce: Date.now() })
          }
          toast(friendly.text)
          return kept
        }
        if (!sent || turnErrorKind(text, meta) === 'busy') {
          announce(false)
          return
        }
        recorded = refreshAdventure().then((st) => {
          const list = Array.isArray(st?.actions) ? [...st.actions].sort(bySeq) : []
          const kept = newestSince(list, baselineId, true, currentUserRef.current)
          if (kept?.id != null) {
            // A ação gravada aparece no feed: leva o jogador até ela.
            window.requestAnimationFrame(() => {
              document.getElementById(`action-${kept.id}`)?.scrollIntoView({ block: 'nearest' })
            })
          }
          return announce(Boolean(kept))
        }).catch(() => announce(false))
      }
      const streamOptions = {
        signal: ctrl.signal,
        onToken: (tok) => {
          if (abortRef.current !== ctrl) return
          const firstToken = !narratingRef.current
          if (firstToken) {
            narratingRef.current = true
            turnPhasesRef.current = []
          }
          if (liveVoice) {
            if (!liveNarratorRef.current) {
              liveNarratorRef.current = createLiveNarrator({
                adventureId: id,
                onError: (err) => toast(`Narração: ${err.message}`),
              })
            }
            liveNarratorRef.current.push(tok)
          }
          setGen((g) => {
            if (!g) return g
            const text = g.text + tok
            if (!firstToken || !g.phaseLabel) return { ...g, text }
            return { ...g, text, phaseLabel: null }
          })
        },
        onEvent: (name, data) => {
          if (abortRef.current !== ctrl) return
          if (name === 'action_check') handleCheckData(data)
          if (name === 'travel' && data?.trip?.notes?.length) toast(data.trip.notes.join(' '), 'ok')
          if (name === 'rules_roll' && data?.action_id != null) {
            setRulesChips((prev) => ({ ...prev, [String(data.action_id)]: data }))
            setSimVersion((v) => v + 1)
          }
          if (name === 'adjudication') {
            if (adjudicationMode(streamMetaRef.current.type) === 'ignore') return
            const view = presentAdjudication(data, { includeDeltas: false })
            if (!view) return
            setLiveBeat((prev) => {
              const next = mergeBeat(prev, view)
              liveBeatRef.current = next
              return next
            })
            window.dispatchEvent(new CustomEvent('aidungeon-live', {
              detail: { type: 'adjudication', adventureId: id, data: view },
            }))
          }
          if (name === 'turn_phase') {
            const prev = turnPhasesRef.current
            const next = reduceTurnPhases(prev, data)
            if (next !== prev) {
              turnPhasesRef.current = next
              const prevLabel = turnPhaseLabel(prev)
              const nextLabel = turnPhaseLabel(next)
              if (prevLabel !== nextLabel) {
                setGen((g) => (g ? { ...g, phaseLabel: nextLabel || null } : g))
              }
            }
          }
          if (name === 'refused') {
            refused = true
            stopLive()
            turnPhasesRef.current = []
            narratingRef.current = false
            const actionId = data?.action_id
            if (actionId != null) {
              setActions((prev) => (prev ?? []).filter((a) => a.id !== actionId))
              seenIdsRef.current.delete(actionId)
              livePlayerIdsRef.current.delete(actionId)
            }
            const sent = sentTextRef.current
            if (sent && !streamMetaRef.current.fromComposer) setInject({ text: sent, nonce: Date.now() })
          }
        },
        onDone: (data) => {
          if (abortRef.current !== ctrl) return
          newBlockIdRef.current = data.player_action?.id ?? data.action?.id ?? null
          setActions((prev) => {
            const merged = applyDone(prev ?? [], data)
            const seen = new Set()
            const out = []
            for (const action of merged) {
              if (action?.id != null) {
                if (seen.has(action.id)) continue
                seen.add(action.id)
              }
              out.push(action)
            }
            for (const actionId of seen) seenIdsRef.current.add(actionId)
            const prevIds = new Set((prev ?? []).map((a) => a.id))
            for (const action of out) {
              if (action?.id != null && !prevIds.has(action.id) && isPlayerAction(action)) {
                livePlayerIdsRef.current.add(action.id)
              }
            }
            return out.sort(bySeq)
          })
          const baked = normalizeActionCheck(data)
          const bakedId = data?.player_action?.id
          if (baked && bakedId != null) {
            awaitingCheckRef.current = false
            setPendingCheck(null)
            setActionChecks((prev) => ({ ...prev, [String(bakedId)]: baked }))
          }
          // O rules_roll chega antes da narração, com efeitos vazios; corpo
          // (sede, fome) e morte só vêm aqui, no fim do turno.
          const doneRules = data.player_action?.rules
          if (doneRules && typeof doneRules === 'object' && bakedId != null) {
            const key = String(bakedId)
            setRulesChips((prev) => ({ ...prev, [key]: { ...(prev[key] || {}), ...doneRules } }))
          }
          setSimVersion((v) => v + 1)
          const metaType = streamMetaRef.current.type
          if (adjudicationMode(metaType) === 'apply' && data.action?.seq != null) {
            const committed = presentAdjudication(data.adjudication, { includeDeltas: true })
            const view = mergeBeat(liveBeatRef.current, committed)
            if (view) setBeatsBySeq((prev) => storeBeat(prev, data.action.seq, view))
          }
          liveBeatRef.current = null
          setLiveBeat(null)
          turnPhasesRef.current = []
          narratingRef.current = false
          genRef.current = null
          setGen(null)
          setLive('')
          window.dispatchEvent(new CustomEvent('aidungeon-cards-sync', {
            detail: { adventureId: id },
          }))
          if (Array.isArray(data.web_sources) && data.web_sources.length) {
            setWebSources(data.web_sources)
          }
          const live = liveNarratorRef.current
          const spokeLive = Boolean(live && data.action?.type === 'continue' && live.finish())
          if (live && !spokeLive) stopLive()
          if (spokeLive && data.action?.id != null) {
            const actionId = data.action.id
            markLiveAction(actionId, true)
            live.done.then(() => markLiveAction(actionId, false))
          }
          if (kind !== 'retry' && data.action?.type === 'continue') {
            const preferences = generationPrefsRef.current
            if (preferences.auto_narrate && !spokeLive) {
              window.setTimeout(() => window.dispatchEvent(new CustomEvent('aidl:auto-narrate', {
                detail: { actionId: data.action.id },
              })), 0)
            }
            if (preferences.auto_see) {
              window.setTimeout(() => requestSee({
                action_seq: data.action.seq, variation: 0,
              }).catch((e) => toast(e.message)), 0)
            }
          }
          refreshAdventure({ replaceActions: false })
        },
        onError: (msg, meta) => fail(msg, meta),
      }
      const pending = openStream
        ? openStream(streamOptions)
        : streamGeneration(path, { body, ...streamOptions })
      return Promise.resolve(pending).then((result) => {
        if (Boolean(result?.done) && !refused) return true
        return recorded || false
      }).catch((e) => {
        if (e?.name === 'AbortError') return
        fail(e)
      })
    },
    [generating, needsCharacter, toast, refreshAdventure, id, promptCharacter, handleCheckData],
  )

  const applyStreamedAction = (prev, data) => {
    const out = [...prev]
    if (data.player_action) out.push(data.player_action)
    if (data.action) out.push(data.action)
    return out
  }

  const sendAction = async (type, text, opts) => {
    if (needsCharacter) {
      openCharacter()
      return
    }
    if (adventureOver) {
      toast(ADVENTURE_ENDED_TEXT)
      return
    }
    if (coop.active) {
      // Rodada simultânea: a intenção espera a mesa; uma só narração resolve todas.
      try {
        const view = await coop.submit(type, text)
        if (shouldAutoResolve(view, { iJustSubmitted: true })) resolveRound(view.round.id)
        else toast('Intenção pronta. Esperando a mesa.')
        return true
      } catch (e) {
        if (isCharacterRequired(e, e)) promptCharacter()
        else toast(e.message || 'Não foi possível enviar a intenção')
      }
      return
    }
    if (queuesIntent) {
      try {
        const res = await api.postAction(id, {
          type,
          text,
          ...(opts?.webSearch ? { web_search: true } : {}),
        })
        const intent = res?.intent
        if (intent?.id) {
          setIntents((prev) => (
            prev.some((item) => item.id === intent.id) ? prev : [...prev, intent]
          ))
        }
        toast('Intenção enviada ao mestre')
        return true
      } catch (e) {
        if (isCharacterRequired(e, e)) {
          promptCharacter()
          return
        }
        toast(e.message || 'Não foi possível enviar a intenção')
      }
      return
    }
    if (turnBlocked) return
    streamMetaRef.current = { type, fromComposer: Boolean(opts?.fromComposer) }
    if (type === 'do' || type === 'say' || type === 'story') {
      streamMetaRef.current.text = text
      awaitingCheckRef.current = true
      awaitingBaselineRef.current = lastPlayerAction(actionsRef.current)?.id ?? null
      sentTextRef.current = text
    }
    return runStream('action', `/adventures/${id}/action`, {
      type,
      text,
      ...(opts?.webSearch ? { web_search: true } : {}),
    }, applyStreamedAction)
  }

  const resolveRound = (roundId) => runStream(
    'action', `/adventures/${id}/coop/resolve`, { round_id: roundId },
    (prev, data) => { coop.refresh(); return applyStreamedAction(prev, data) },
  )

  const approveIntent = (intent) => {
    if (!intent?.id || generating) return
    streamMetaRef.current = { type: 'do' }
    return runStream(
      'action',
      `/adventures/${id}/intents/${encodeURIComponent(intent.id)}/approve`,
      null,
      applyStreamedAction,
    )
  }

  // Viagem pelo mapa é um turno: o mapa fecha e a chegada entra no feed.
  const travelFromMap = async (target) => {
    const body = travelRequest(target)
    const blocked = travelBlocker({
      needsCharacter, adventureOver, coopActive: coop.active,
      turnBlocked: !queuesIntent && turnBlocked, generating,
    })
    if (!body || blocked) {
      if (blocked) toast(blocked)
      return
    }
    if (queuesIntent) {
      try {
        const intent = (await requestTravelIntent(id, body))?.intent
        if (intent?.id) setIntents((prev) => (prev.some((item) => item.id === intent.id) ? prev : [...prev, intent]))
        toast('Pedido de viagem enviado ao mestre')
        closeMap()
      } catch (e) {
        toast(e.message || 'Não foi possível pedir a viagem')
      }
      return
    }
    closeMap()
    streamMetaRef.current = { type: 'do' }
    sentTextRef.current = ''
    await runStream('action', travelTurnPath(id), body, applyStreamedAction)
    refreshPlayer()
    setDockRefresh((value) => value + 1)
  }

  const rejectIntent = async (intent) => {
    if (!intent?.id) return
    try {
      await api.rejectIntent(id, intent.id)
      setIntents((prev) => prev.filter((item) => item.id !== intent.id))
    } catch (e) {
      toast(e.message || 'Não foi possível rejeitar')
    }
  }

  const doContinue = () => {
    if (needsCharacter) {
      openCharacter()
      return
    }
    if (adventureOver) {
      toast(ADVENTURE_ENDED_TEXT)
      return
    }
    if (turnBlocked) return
    streamMetaRef.current = { type: 'continue' }
    return runStream('continue', `/adventures/${id}/continue`, null, (prev, data) =>
      data.action ? [...prev, data.action] : prev,
    )
  }

  const doRetry = () => {
    if (needsCharacter) {
      openCharacter()
      return
    }
    if (turnBlocked) return
    streamMetaRef.current = { type: 'retry' }
    setLiveBeat(null)
    liveBeatRef.current = null
    return runStream('retry', `/adventures/${id}/retry`, null, (prev, data) => {
      if (!data.action) return prev
      return prev.map((a) => (a.seq === data.action.seq ? data.action : a))
    })
  }

  const stop = async () => {
    try {
      await api.cancelGeneration(id)
    } catch (e) {
      if (e?.code !== 'no_generation_in_progress') toast(e.message)
    } finally {
      abortRef.current?.abort()
      liveNarratorRef.current?.stop()
      liveNarratorRef.current = null
      turnPhasesRef.current = []
      narratingRef.current = false
      genRef.current = null
      setGen(null)
      setLive('')
      refreshAdventure({ forceActions: true })
    }
  }

  const doUndo = async () => {
    try {
      const res = await api.undo(id)
      const removedIds = new Set((res.removed ?? []).map((a) => a.id))
      const removedKeys = new Set([...removedIds].map((item) => String(item)))
      setActions((prev) => (prev ?? []).filter((a) => !removedIds.has(a.id)))
      setActionChecks((prev) => {
        const next = {}
        for (const [key, value] of Object.entries(prev)) {
          if (!removedKeys.has(key)) next[key] = value
        }
        return next
      })
      setPendingCheck(null)
      awaitingCheckRef.current = false
      for (const removedId of removedIds) livePlayerIdsRef.current.delete(removedId)
      setChoices([])
      setWebSources([])
      setLiveBeat(null)
      liveBeatRef.current = null
      setBeatsBySeq((prev) => dropBeats(prev, (res.removed ?? []).map((action) => action.seq)))
      window.dispatchEvent(new CustomEvent('aidungeon-cards-sync', {
        detail: { adventureId: id },
      }))
      toast('Último turno desfeito.', 'ok')
    } catch (e) {
      toast(friendlyTurnError(e).text)
    }
  }

  const requestSee = useCallback(async ({ action_seq, extra_prompt, variation = 0 }) => {
    setSeeing(true)
    try {
      const r = await api.see(id, { action_seq, extra_prompt, variation })
      if (r?.action) {
        if (r.action.id != null) seenIdsRef.current.add(r.action.id)
        setActions((prev) => {
          const list = prev ?? []
          if (r.action.id != null && list.some((a) => a.id === r.action.id)) return list
          return [...list, r.action].sort(bySeq)
        })
        setSeeing(false)
        toast('Imagem gerada.', 'ok')
        return r
      }
      if (!r?.job_id) {
        setSeeing(false)
        toast('Não foi possível iniciar a pintura.')
        return r
      }
      seeJobRef.current = String(r.job_id)
      return r
    } catch (e) {
      seeJobRef.current = null
      setSeeing(false)
      throw e
    }
  }, [id, toast])

  const handleJobsChange = useCallback((jobs) => {
    const jobId = seeJobRef.current
    if (!jobId) return
    const job = jobs.find((item) => String(item.id) === jobId)
    if (!job || ['preparing', 'pending', 'running'].includes(job.status)) return
    seeJobRef.current = null
    setSeeing(false)
    if (job.status === 'done') {
      const action = job.result?.image?.action
      if (action) {
        if (action.id != null) seenIdsRef.current.add(action.id)
        setActions((prev) => {
          const list = prev ?? []
          if (action.id != null && list.some((a) => a.id === action.id)) return list
          return [...list, action].sort(bySeq)
        })
      }
      toast('Imagem gerada.', 'ok')
    } else if (job.status === 'canceled') {
      toast('Pintura cancelada.')
    } else {
      toast(job.error || 'Não foi possível pintar a cena.')
    }
  }, [toast])

  const retrySee = useCallback((job) => {
    const payload = job.payload || {}
    if (payload.action_seq == null) {
      throw new Error('Esta tarefa não tem os dados necessários para uma nova tentativa.')
    }
    return requestSee({
      action_seq: payload.action_seq,
      extra_prompt: payload.extra_prompt || undefined,
      variation: payload.variation ?? 0,
    })
  }, [requestSee])

  const doSee = async (variation = 0) => {
    const target = [...(actions || [])].reverse().find(
      (a) => a.type === 'continue' || a.type === 'start' || a.type === 'story',
    )
    if (!target || seeing || generating) return
    setSeeOpen(false)
    try {
      const extra = seePrompt.trim()
      const r = await requestSee({
        action_seq: target.seq,
        extra_prompt: extra || undefined,
        variation,
      })
      if (r?.action || r?.job_id) setSeePrompt('')
    } catch (e) {
      toast(e.message)
    }
  }

  // Sugestão tocada vai para o campo: o jogador revisa, muda e envia.
  const pickChoice = (choice) => {
    if (generating || actionLocked || adventureOver) return
    const fill = choiceFill(choice)
    if (!fill) return
    setIdeasPinned(false)
    setInject({ text: fill.text, type: fill.type, nonce: Date.now() })
  }

  // Ramo independente da campanha, aberto na hora (o mesmo "Duplicar" do início).
  const duplicateCampaign = async () => {
    if (duplicating) return
    setDuplicating(true)
    toast('Duplicando a campanha…', 'ok')
    try {
      const copy = await duplicateAdventure(id)
      toast(`Cópia criada: “${copy?.title || 'cópia'}”`, 'ok')
      const path = copyPlayPath(copy)
      if (path) navigate(path)
    } catch (e) {
      toast(e.message || 'Não foi possível duplicar a campanha.')
    } finally {
      setDuplicating(false)
    }
  }

  // Botão "ideias" do compositor: pede as sugestões na hora.
  const askIdeas = async () => {
    if (ideasBusy || generating || actionLocked || adventureOver) return
    setIdeasBusy(true)
    try {
      const rows = usableChoices(await api.getChoices(id))
      if (genRef.current) return
      setChoices(rows)
      setIdeasPinned(rows.length > 0)
      if (rows.length === 0) toast(NO_IDEAS_TEXT)
    } catch (e) {
      toast(friendlyTurnError(e).kind ? friendlyTurnError(e).text : IDEAS_FAILED_TEXT)
    } finally {
      setIdeasBusy(false)
    }
  }

  const saveEdit = async (action, text) => {
    try {
      const updated = await api.patchAction(action.id, text)
      setActions((prev) => prev.map((a) => (a.id === updated.id ? updated : a)))
      setEditing(null)
      toast('Ação editada.', 'ok')
    } catch (e) {
      toast(e.message)
    }
  }

  // Quem pode falar na narração: o jogador, quem está na cena e o grupo do
  // motor. Fala de alguém fora dessa lista fica sem rótulo, nunca com nome inventado.
  const speakerKey = [
    playerCard?.title,
    ...(sceneInfo?.cast || []).map((npc) => npc?.title),
    ...(simHud?.party || []).map((row) => row?.name),
    ...(simHud?.foes || []).map((row) => row?.name),
  ].filter((name) => typeof name === 'string' && name.trim()).join('\u0000')
  const speakerNames = useMemo(() => (speakerKey ? [...new Set(speakerKey.split('\u0000'))] : []), [speakerKey])
  // NPCs com quem dá para conversar pelo feed (nome de quem fala e menu "…").
  const talkList = talkTargets(adventure?.story_cards, playerCard?.id || '')
  const talkListKey = talkKey(talkList)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const talkCards = useMemo(() => talkList, [talkListKey])

  if (error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 p-8 text-center bg-canvas text-primary">
        <p className="text-danger-300">
          {error.status === 0
            ? 'Não foi possível falar com o servidor (http://127.0.0.1:8000). Ele está no ar?'
            : error.message}
        </p>
        <div className="flex gap-2">
          <button
            onClick={load}
            className="flex items-center gap-1.5 rounded-xl bg-accent-pri px-4 py-2 text-xs font-semibold text-canvas hover:bg-accent-hov transition"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>Tentar de novo</span>
          </button>
          <Link
            to="/"
            className="flex items-center gap-1.5 rounded-xl border border-subtle px-4 py-2 text-xs text-secondary hover:bg-elevated transition"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            <span>Voltar ao início</span>
          </Link>
        </div>
      </div>
    )
  }

  if (!adventure || actions === null) {
    return <div className="flex h-full items-center justify-center text-xs text-muted bg-canvas">Carregando a aventura…</div>
  }

  const lastAction = actions[actions.length - 1]
  const canShare = !!(session?.admin || (adventure.owner && currentUser === adventure.owner))
  const myTurn = !!(adventure.turn_mode && currentUser && currentUser === (adventure.turn_user || ''))
  const canRetry = !generating && !turnBlocked && !needsCharacter && lastAction?.type === 'continue'
  const canUndo = !generating && actions.some((a) => a.type !== 'start')
  // Mesa compartilhada: só o dono desfaz (o servidor recusa os demais).
  const mayUndo = canUndoAtTable({ participants: coop.view?.participants?.length, isOwner: coop.view?.me?.is_owner })
  const canSee = !generating && !seeing && actions.some((a) => a.type === 'continue')
  const lastAiTextId = lastMatchingAction(actions, (a) => a.type === 'continue')?.id
  const latestStoryText = lastMatchingAction(
    actions,
    (a) => a.type !== 'do' && a.type !== 'say' && a.type !== 'see',
  )?.text
  const showChoices = !generating && (!inputDirty || ideasPinned) && choices.length > 0
  const lastPlayer = lastMatchingAction(actions, isPlayerAction)

  // Typography Preferences mapping
  const colWidthCls = {
    compact: 'max-w-[560px] 2xl:max-w-[640px]',
    standard: 'max-w-[720px] xl:max-w-[780px] 2xl:max-w-[880px]',
    wide: 'max-w-[880px] 2xl:max-w-[1040px]',
    full: 'max-w-full px-2',
  }[readerPrefs?.columnWidth || 'standard']

  const fontFamilyCls = {
    serif: 'font-prose',
    sans: 'font-sans',
    mono: 'font-mono',
  }[readerPrefs?.fontFamily || 'serif']

  const lineHeightValue = {
    normal: 1.5,
    relaxed: 1.75,
    loose: 2.0,
  }[readerPrefs?.lineHeight || 'relaxed']

  const fontSizeValue = readerPrefs?.fontSize || 19

  const packOn = !!(adventure?.sim_state?.pack)
  const controlsContent = uiProfile ? (
    <GamePanel
      profile={uiProfile}
      state={uiState}
      disabled={generating || actionLocked || needsCharacter || adventureOver}
      regenerating={regeneratingProfile}
      onStateChange={handleUiStateChange}
      onSend={sendAction}
      onInsert={insertToInput}
      onRegenerate={regenerateProfile}
      inline={true}
      adventureId={id}
      packOn={packOn}
    />
  ) : null

  return (
    <div className="play-shell flex h-full w-full min-w-0 max-w-full overflow-hidden bg-canvas text-primary">
      {/* LEFT COLUMN: Main Story Pane */}
      <div className="play-main relative flex h-full min-h-0 min-w-0 max-w-full flex-1 flex-col overflow-hidden">
        {/* Topo: só o essencial do turno; o resto fica no menu ⋯ */}
        <header className="relative z-30 flex min-w-0 shrink-0 items-center gap-2 border-b border-subtle/70 bg-canvas/95 px-2 py-1 pt-[max(0.25rem,env(safe-area-inset-top))] backdrop-blur">
          <Link
            to="/"
            title="Voltar ao início"
            aria-label="Voltar ao início"
            className="flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full text-secondary hover:bg-elevated hover:text-primary transition"
          >
            <ArrowLeft className="w-4 h-4" />
          </Link>

          <h1 className="display-serif min-w-0 flex-1 truncate text-sm font-semibold tracking-tight text-primary sm:text-base">
            {adventure.title}
          </h1>

          <div className="flex shrink-0 items-center gap-1 sm:gap-1.5">
            {/* A leitura cinematográfica tem o próprio controle: um som de cada vez. */}
            {!novelOpen && (
              <SceneSoundtrack
                campaignId={id}
                version={sceneTheme.version}
                onUserChange={sceneTheme.noteChange}
              />
            )}
            <AdventureJobs
              adventureId={id}
              onJobsChange={handleJobsChange}
              onRetrySee={retrySee}
              watching={seeing}
            />

            {generating ? (
              <button
                onClick={stop}
                className="flex h-10 items-center gap-1.5 rounded-full bg-danger-800 px-4 text-xs font-semibold text-white shadow transition hover:bg-danger-700"
                title="Parar a geração"
              >
                <Square className="w-3.5 h-3.5 fill-current" />
                <span>Parar</span>
              </button>
            ) : (
              <>
                {mayUndo && <button
                  onClick={doUndo}
                  disabled={!canUndo}
                  aria-label="Desfazer o último turno"
                  title="Desfaz a última ação sua e a resposta da IA"
                  className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-secondary transition hover:bg-elevated hover:text-primary disabled:cursor-not-allowed disabled:opacity-30"
                >
                  <Undo2 className="w-4 h-4" />
                </button>}
                <RedoButton adventureId={id} actions={actions} generating={generating} onRedone={() => refreshAdventure({ forceActions: true })} />
                <button
                  onClick={doRetry}
                  disabled={!canRetry}
                  aria-label="Gerar de novo a última resposta"
                  title={needsCharacter ? 'Crie seu personagem para jogar' : (turnBlocked ? 'Aguarde a sua vez' : (canRetry ? 'Gerar de novo a última resposta' : 'Disponível depois de uma resposta da IA'))}
                  className="hidden h-10 w-10 shrink-0 items-center justify-center rounded-full text-secondary transition hover:bg-elevated hover:text-primary disabled:cursor-not-allowed disabled:opacity-30 sm:flex"
                >
                  <RotateCcw className="w-4 h-4" />
                </button>
                <button
                  onClick={doContinue}
                  disabled={generating || turnBlocked || needsCharacter || adventureOver}
                  aria-label="Continuar a narração"
                  title={adventureOver ? ADVENTURE_ENDED_TEXT : (needsCharacter ? 'Crie seu personagem para jogar' : (turnBlocked ? 'Aguarde a sua vez' : 'A IA escreve o próximo parágrafo'))}
                  className="flex h-10 items-center gap-1.5 rounded-full bg-accent-pri px-3 text-xs font-semibold text-canvas shadow transition hover:bg-accent-hov disabled:opacity-40 sm:px-4"
                >
                  <PlayIcon className="w-3.5 h-3.5 fill-current" />
                  <span className="hidden sm:inline">Continuar</span>
                </button>
              </>
            )}

            <button
              ref={menuButtonRef}
              type="button"
              onClick={() => setMobileMenuOpen((open) => !open)}
              aria-label="Mais ações"
              aria-haspopup="menu"
              aria-expanded={mobileMenuOpen}
              title="Mais ações"
              className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full transition hover:bg-elevated hover:text-primary ${
                mobileMenuOpen ? 'bg-elevated text-primary' : 'text-secondary'
              }`}
            >
              <MoreHorizontal className="h-5 w-5" />
              <MenuUnreadDot />
            </button>
          </div>

          {mobileMenuOpen && (
            <>
              <button
                type="button"
                aria-label="Fechar o menu"
                className="fixed inset-0 z-40 cursor-default"
                onClick={() => setMobileMenuOpen(false)}
              />
              <div
                ref={menuDialogRef}
                role="menu"
                aria-label="Mais ações"
                className="absolute right-3 top-full z-50 mt-1 max-h-[calc(100dvh-5rem)] w-64 overflow-y-auto rounded-xl border border-subtle bg-surface p-1 shadow-2xl"
              >
                <MenuItem
                  icon={seeing ? LoaderCircle : ImageIcon}
                  disabled={seeing || generating}
                  onClick={() => {
                    setMobileMenuOpen(false)
                    if (!canSee) {
                      toast(seeing
                        ? 'A imagem ainda está sendo pintada.'
                        : 'Disponível depois que a IA escreve uma resposta')
                      return
                    }
                    setSeeOpen(true)
                  }}
                >
                  {seeing ? 'Pintando a cena…' : 'Pintar a cena'}
                </MenuItem>
                {!generating && (
                  <MenuItem
                    icon={RotateCcw}
                    className="sm:hidden"
                    disabled={!canRetry}
                    onClick={() => { setMobileMenuOpen(false); doRetry() }}
                  >
                    Gerar de novo a última resposta
                  </MenuItem>
                )}
                <MenuItem
                  icon={isWide && isInspectorDocked ? PanelRightClose : PanelRight}
                  onClick={() => {
                    setMobileMenuOpen(false)
                    if (isWide) setIsInspectorDocked((docked) => !docked)
                    else setDrawerOpen(true)
                  }}
                >
                  {isWide && isInspectorDocked ? 'Fechar o painel lateral' : 'Fichas, NPCs e memória'}
                </MenuItem>
                <MenuItem icon={SlidersHorizontal} onClick={() => { setMobileMenuOpen(false); setPrefsOpen(true) }}>
                  Preferências desta aventura
                </MenuItem>
                <MenuItem icon={Activity} onClick={() => { setMobileMenuOpen(false); setFeedOpen(true) }}>
                  Atividade do mundo
                </MenuItem>
                {sceneTheme.manual && (
                  <MenuItem
                    icon={Music}
                    onClick={() => {
                      setMobileMenuOpen(false)
                      sceneTheme.followScene()
                      toast('A trilha volta a acompanhar a cena.', 'ok')
                    }}
                  >
                    Trilha: seguir a cena
                  </MenuItem>
                )}
                <MenuItem
                  icon={duplicating ? LoaderCircle : CopyPlus}
                  disabled={duplicating || generating}
                  onClick={() => { setMobileMenuOpen(false); duplicateCampaign() }}
                >
                  {duplicating ? 'Duplicando…' : 'Duplicar campanha'}
                </MenuItem>
                <MenuItem icon={HelpCircle} onClick={() => { setMobileMenuOpen(false); setAskOpen(true) }}>
                  Perguntar ao narrador
                </MenuItem>
                <MenuItem icon={NotificationsIcon} onClick={() => { setMobileMenuOpen(false); openNotifications() }}><NotificationsMenuLabel /></MenuItem>
                {!canShare && <MenuItem icon={BookOpen} onClick={() => { setMobileMenuOpen(false); window.dispatchEvent(new CustomEvent('aidl:share-scene', { detail: { adventureId: id } })) }}>Compartilhar cena</MenuItem>}
                {canShare && (
                  <>
                    <div className="my-1 h-px bg-subtle" />
                    <MenuItem icon={Users} onClick={() => { setMobileMenuOpen(false); setShareOpen(true) }}>
                      Compartilhar
                    </MenuItem>
                    <MenuItem icon={Upload} onClick={() => { setMobileMenuOpen(false); setPublishOpen(true) }}>
                      Publicar
                    </MenuItem>
                    <MenuItem icon={BookOpen} onClick={() => { setMobileMenuOpen(false); window.dispatchEvent(new CustomEvent('aidl:share-scene', { detail: { adventureId: id } })) }}>Compartilhar cena</MenuItem>
                    <MenuItem icon={Puzzle} onClick={() => { setMobileMenuOpen(false); setModsOpen(true) }}>
                      Mods
                    </MenuItem>
                  </>
                )}
                <div className="my-1 h-px bg-subtle" />
                <MenuItem icon={Type} onClick={() => { setMobileMenuOpen(false); setShowReaderModal(true) }}>
                  Tipografia e tema
                </MenuItem>
                <MenuItem icon={BookOpen} onClick={() => { setMobileMenuOpen(false); openNovel() }}>
                  Cena (visual novel)
                </MenuItem>
                <MenuItem icon={SettingsIcon} to="/settings" onClick={() => setMobileMenuOpen(false)}>
                  Configurações
                </MenuItem>
              </div>
            </>
          )}

          <GenerationPreferences
            adventure={adventure}
            onSaved={(uiState) => setAdventure((current) => ({ ...current, ui_state: uiState }))}
            open={prefsOpen}
            onOpenChange={setPrefsOpen}
            anchorRef={menuButtonRef}
            hideTrigger
          />
          <LiveFeed
            adventureId={id}
            open={feedOpen}
            onOpenChange={setFeedOpen}
            anchorRef={menuButtonRef}
            hideTrigger
          />
        </header>

        <MiniHud
          profile={uiProfile}
          state={uiState}
          playerCard={playerCard}
          hud={simHud}
          scene={sceneInfo}
          onOpenCharacter={levelUp.pending > 0 ? levelUp.show : openCharacter}
          characterBadge={levelUp.pending}
          onOpenJournal={openJournal}
          onOpenMap={openMap}
          onOpenNovel={openNovel}
          novelOpen={novelOpen}
          onOpenChat={coop.shared ? coop.openChat : undefined}
          chatUnread={coop.chatUnread}
        />

        <div className="play-reading flex min-w-0 flex-1 flex-col">
          <div className="play-stage min-w-0">
            <SceneBackdrop
              adventureId={id}
              refreshKey={dockRefresh}
              storyText={latestStoryText}
              generating={generating}
              playerAction={lastPlayer}
              onSceneChange={setSceneInfo}
            />
            <Suspense fallback={null}>
              <ChatAvatarDock
                adventureId={id}
                storyText={latestStoryText}
                refreshKey={dockRefresh}
                spotlightIds={[
                  ...spotlightIds(liveBeat),
                  ...spotlightIds(beatsBySeq[String(lastMatchingAction(actions, (action) => action?.type === 'continue')?.seq)]),
                ]}
                beatSeqs={[
                  lastPlayer?.seq,
                  lastMatchingAction(actions, (action) => action?.type === 'continue')?.seq,
                ]}
                visualHints={{
                  ...visualHints(beatsBySeq[String(lastMatchingAction(actions, (action) => action?.type === 'continue')?.seq)]),
                  ...visualHints(liveBeat),
                }}
                hud={simHud}
                playerCardId={playerCard?.id || ''}
                onOpenCard={(card) => {
                  // Como no Voyage: um clique no retrato de um NPC abre a conversa
                  // na própria cena; o seu cartão abre a ficha.
                  const action = castCardAction(card, playerCard?.id || '')
                  if (action === 'character') openCharacter()
                  else if (action === 'talk') setTalkCard(card)
                  else openNpcs()
                }}
                widthClass={colWidthCls}
                sceneCast={sceneInfo?.cast || []}
              />
            </Suspense>
          </div>

          <div className="play-story-pane flex min-h-0 min-w-0 max-w-full flex-1 flex-col bg-canvas">
            {generating && (
              <div
                className="shrink-0 border-b border-accent-pri/30 bg-canvas/95 px-4 py-1.5 text-sm text-accent-pri"
                role="status"
                aria-live="polite"
              >
                {gen.phaseLabel || (gen.text ? 'Narrando' : 'Preparando narrativa')}
              </div>
            )}

            {adventure.turn_mode && (
              <div
                className={`shrink-0 border-b px-4 py-2 text-center text-sm font-semibold ${
                  myTurn
                    ? 'border-accent-pri/40 bg-accent-hov/15 text-accent-pri'
                    : 'border-accent-pri/40 bg-accent-pri/15 text-accent-pri'
                }`}
                role="status"
              >
                {myTurn ? '🎲 Sua vez' : `🎲 Vez de ${adventure.turn_user || '…'}`}
              </div>
            )}

            <RecapCard view={recap.view} onDismiss={recap.dismiss} widthClass={colWidthCls} />
            <main
              ref={feedRef}
              onScroll={onFeedScroll}
              tabIndex={0}
              aria-label="História. Setas, Page Up, Page Down, Home e End rolam o texto."
              className="outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent-pri/60 min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-y-contain px-4 py-3 sm:px-6 sm:py-4"
            >
              <div
                className={`mx-auto flex w-full min-w-0 flex-col gap-4 transition-all duration-150 ${colWidthCls} ${fontFamilyCls}`}
                style={{
                  fontSize: fontSizeValue,
                  lineHeight: lineHeightValue,
                }}
              >
                {actions.length === 0 && !generating && (
                  <div className="rounded-2xl border border-dashed border-subtle p-8 text-center text-xs text-muted">
                    <p className="font-semibold text-primary mb-1">Uma aventura nova começa.</p>
                    <p>Envie uma ação de <b>História</b> abaixo para abrir a cena, ou pressione <b>▶ Continuar</b> para a IA narrar o começo.</p>
                  </div>
                )}

                {visibleStart > 0 && (
                  <button
                    type="button"
                    onClick={loadEarlier}
                    className="self-center rounded-full border border-subtle bg-surface px-4 py-2 text-xs font-semibold text-secondary hover:bg-elevated hover:text-primary transition"
                  >
                    Carregar {Math.min(FEED_PAGE_SIZE, visibleStart)} ações anteriores
                  </button>
                )}

                {visibleActions.map((a, index) => {
                  const check = a?.id != null ? actionChecks[String(a.id)] : null
                  const rules = a?.id != null ? (feedRules[String(a.id)] || null) : null
                  return (
                    <StoryFeedItem
                      key={a.id ?? a.seq ?? `${visibleStart + index}`}
                      action={a}
                      check={check}
                      rules={rules}
                      beat={a?.type === 'continue' && a.seq != null ? beatsBySeq[String(a.seq)] : null}
                      onEdit={setEditing}
                      disabled={generating}
                      isLatest={a.id === lastAiTextId}
                      adventureId={id}
                      speakers={speakerNames}
                      talkCards={talkCards}
                      onTalk={setTalkCard}
                    />
                  )
                })}

                {generating && liveBeat ? <TurnBeat beat={liveBeat} /> : null}

                {/* Streaming Cursor Block */}
                {generating && (
                  <div className="animate-fade-in border-l-2 border-accent-pri/70 pl-4">
                    <div className="mb-1.5 flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.18em] text-accent-pri">
                      <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-accent-pri" />
                      {gen.phaseLabel || (gen.text ? 'Narrando' : 'Preparando narrativa')}
                    </div>
                    <p className="streaming-cursor whitespace-pre-wrap font-prose text-primary">
                      {loosenProse(gen.text)}
                    </p>
                  </div>
                )}

                {!generating && live && (
                  <div className="animate-fade-in border-l-2 border-accent-pri/70 pl-4">
                    <div className="mb-1.5 flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.18em] text-accent-pri">
                      <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-accent-pri" />
                      Narrando
                    </div>
                    <p className="streaming-cursor whitespace-pre-wrap font-prose text-primary">
                      {loosenProse(live)}
                    </p>
                  </div>
                )}

                {/* See image generation placeholder */}
                {seeing && (
                  <div className="rounded-xl border border-subtle bg-elevated/60 p-4 animate-fade-in">
                    <div className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-accent-pri">
                      <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-accent-pri" />
                      Gerando a pintura da cena… (pode levar de 20 a 60 segundos)
                    </div>
                    <div className="flex h-48 items-center justify-center rounded-xl border border-dashed border-subtle text-xs text-muted">
                      Pintando a cena...
                    </div>
                  </div>
                )}
              </div>
            </main>
          </div>
        </div>

        {panelOpen && !isInspectorDocked && (
          <div
            className="fixed inset-0 z-40 flex items-end justify-center bg-black/60 backdrop-blur-sm sm:items-stretch sm:justify-end"
            onPointerDown={(event) => {
              if (event.target === event.currentTarget) setPanelOpen(false)
            }}
          >
            <aside
              ref={panelDialogRef}
              role="dialog"
              aria-modal="true"
              aria-label="Controles do jogo"
              className="flex min-h-0 max-h-[min(70dvh,var(--app-height,100dvh))] w-full min-w-0 max-w-full flex-col overflow-hidden border-t border-subtle bg-surface shadow-2xl sm:h-full sm:max-h-full sm:w-[min(24rem,calc(100%-1rem))] sm:border-l sm:border-t-0"
              onPointerDown={(event) => event.stopPropagation()}
            >
              <GamePanel
                profile={uiProfile}
                state={uiState}
                disabled={generating || actionLocked || needsCharacter || adventureOver}
                regenerating={regeneratingProfile}
                onStateChange={handleUiStateChange}
                onSend={sendAction}
                onInsert={insertToInput}
                onRegenerate={regenerateProfile}
                onClose={() => setPanelOpen(false)}
                adventureId={id}
                packOn={packOn}
                embedded
              />
            </aside>
          </div>
        )}

        {/* Suggestion Choices Chips */}
        {showChoices && (
          <div className="z-10 min-w-0 max-w-full border-t border-subtle bg-surface/95 px-3 py-1 backdrop-blur">
            <div className="mx-auto flex w-full max-w-4xl items-center gap-2 overflow-x-auto 2xl:max-w-5xl">
              <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wider text-muted">
                Sugestões:
              </span>
              {choices.map((c, i) => (
                <button
                  key={i}
                  onClick={() => pickChoice(c)}
                  disabled={actionLocked || adventureOver}
                  title={adventureOver ? ADVENTURE_ENDED_TEXT : (actionLocked ? 'Aguarde a sua vez' : `${c.text} — Colocar no campo para revisar antes de enviar`)}
                  className="flex min-h-10 w-[75%] shrink-0 items-center gap-1.5 rounded-lg border border-subtle bg-elevated px-2 py-1 text-left text-xs text-primary sm:min-h-8 sm:w-auto sm:min-w-0 sm:flex-1 hover:border-accent-pri hover:text-primary transition disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <span className="text-[10px] font-bold uppercase text-accent-pri">{choiceTypeLabel(c.type, uiProfile?.tabs) || c.type}</span>
                  <span className="min-w-0 truncate sm:line-clamp-2 sm:whitespace-normal sm:break-words">{c.text}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {webSources.length > 0 && (
          <div className="z-10 min-w-0 max-w-full border-t border-subtle bg-surface/95 px-3 py-1 backdrop-blur">
            <div className="mx-auto flex w-full max-w-4xl items-center gap-2 overflow-x-auto 2xl:max-w-5xl">
              <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wider text-muted">
                🌐 Fontes:
              </span>
              {webSources.map((s, i) => {
                const safe = typeof s.url === 'string' && /^https?:\/\//i.test(s.url)
                const chip = 'min-h-8 shrink-0 truncate max-w-[14rem] rounded-full border border-subtle bg-elevated px-3 py-1 text-xs'
                return safe ? (
                  <a
                    key={s.url || i}
                    href={s.url}
                    target="_blank"
                    rel="noreferrer"
                    className={`${chip} text-secondary hover:border-accent-pri hover:text-primary transition`}
                  >
                    {s.title}
                  </a>
                ) : (
                  <span key={s.url || i} className={`${chip} text-muted`}>
                    {s.title}
                  </span>
                )
              })}
              <button
                type="button"
                onClick={() => setWebSources([])}
                title="Dispensar fontes"
                aria-label="Dispensar fontes"
                className="min-h-8 shrink-0 rounded-full border border-subtle bg-elevated px-2.5 py-1 text-xs text-muted hover:text-primary transition"
              >
                ✕
              </button>
            </div>
          </div>
        )}


        <CoopPanel coop={coop} busy={generating} onResolve={resolveRound} onNewCharacter={promptCharacter} />

        <DmTray
          enabled={dmMode}
          isDm={isDm}
          intents={intents}
          busy={generating}
          onApprove={approveIntent}
          onReject={rejectIntent}
        />

        {adventureOver && (
          <div className="border-t border-danger-500/40 bg-danger-950/50 px-4 py-2 text-center text-sm text-danger-200" role="status">
            {ADVENTURE_ENDED_TEXT}
            <button
              type="button"
              onClick={openJournal}
              className="ml-2 underline decoration-danger-400/70 hover:text-danger-50"
            >
              Abrir Diário
            </button>
          </div>
        )}

        {needsCharacter && (
          <div className="border-t border-warn-600/40 bg-warn-950/50 px-4 py-2 text-center text-sm text-warn-200">
            Crie seu personagem para jogar.
            <button
              type="button"
              onClick={openCharacter}
              className="ml-2 underline decoration-warn-400/70 hover:text-warn-50"
            >
              Abrir ficha
            </button>
          </div>
        )}

        {/* Fixed Bottom Input Bar */}
        <InputBar
          disabled={generating}
          disabledTurn={actionLocked || needsCharacter || adventureOver}
          onSend={sendAction}
          draftKey={id}
          onTextChange={(t) => setInputDirty(t.trim().length > 0)}
          tabs={uiProfile?.tabs}
          inject={inject}
          onIdeas={askIdeas}
          ideasBusy={ideasBusy}
          usablesFor={id}
          usablesKey={simVersion}
          storyActions={Array.isArray(uiState?._actions) ? uiState._actions : []}
          panelAvailable={(uiProfile?.widgets ?? []).length > 0}
          panelOpen={panelOpen}
          onTogglePanel={() => {
            if (isInspectorDocked) {
              setInspectorTab('controls')
            } else {
              setPanelOpen((o) => !o)
            }
          }}
        />
      </div>

      {/* RIGHT COLUMN: Docked Inspector (Desktop >= 1024px) */}
      {isInspectorDocked && isWide && (
        <div className="hidden h-full min-h-0 w-[min(22rem,32%)] max-w-[22rem] shrink-0 overflow-hidden border-l border-subtle bg-surface lg:flex">
          <InspectorPane
            adventure={adventure}
            currentUser={currentUser}
            onAdventureChange={setAdventure}
            tab={inspectorTab}
            setTab={setInspectorTab}
            onClose={() => setIsInspectorDocked(false)}
            isDocked={true}
            controlsComponent={controlsContent}
            simVersion={simVersion}
          />
        </div>
      )}

      {/* Mobile Slide-Over Drawer (< 1024px or requested) */}
      <Drawer
        open={drawerOpen}
        onClose={() => {
          setDrawerOpen(false)
          setDockRefresh((k) => k + 1)
        }}
        adventure={adventure}
        currentUser={currentUser}
        onAdventureChange={setAdventure}
        tab={inspectorTab}
        setTab={setInspectorTab}
        controlsComponent={controlsContent}
        simVersion={simVersion}
      />

      {/* Action Edit Modal */}
      {editing && (
        <EditActionModal
          action={editing}
          onClose={() => setEditing(null)}
          onSave={saveEdit}
        />
      )}

      {seeOpen && (
        <Modal
          title="Pintar a cena"
          icon={Paintbrush}
          onClose={() => setSeeOpen(false)}
          footer={(
            <>
              <button type="button" onClick={() => setSeeOpen(false)} className={btnSecondary}>
                Cancelar
              </button>
              <button
                type="button"
                onClick={() => {
                  const nextVariation = seeVariation + 1
                  setSeeVariation(nextVariation)
                  doSee(nextVariation)
                }}
                className={btnSecondary}
                title={`Gerar a variação ${seeVariation + 1} da cena`}
              >
                Gerar variação
              </button>
              <button type="button" onClick={() => doSee(0)} className={btnPrimary}>
                Pintar a cena
              </button>
            </>
          )}
        >
          <Field label="Detalhe visual (opcional)" hint="Em branco, a cena é pintada como a história a descreve.">
            <textarea
              value={seePrompt}
              onChange={(e) => setSeePrompt(e.target.value)}
              rows={3}
              data-autofocus=""
              placeholder='ex.: "ao pôr do sol, chuva na pedra"'
              className={`${inputCls} resize-y`}
            />
          </Field>
        </Modal>
      )}

      {/* Reader Typography Modal */}
      <ReaderPreferencesModal
        isOpen={showReaderModal}
        onClose={() => setShowReaderModal(false)}
      />

      {shareOpen && (
        <ShareModal
          adventureId={id}
          owner={adventure.owner || ''}
          onClose={() => setShareOpen(false)}
          onChanged={applySharing}
        />
      )}

      {publishOpen && <PublicationModal adventure={adventure} onClose={() => setPublishOpen(false)} />}
      {modsOpen && <ModsModal adventureId={id} onClose={() => setModsOpen(false)} />}

      {characterOpen && (
        <CharacterModal
          adventureId={id}
          rules={adventure.character_rules || ''}
          card={characterCard}
          loading={characterLoading}
          onClose={() => setCharacterOpen(false)}
          onSaved={(card) => {
            setCharacterCard(card)
            setPlayerCard(card)
            setNeedsCharacter(false)
            setCharacterOpen(false)
            toast('Personagem salvo.', 'ok')
          }}
        />
      )}
      {levelUp.open && (
        <LevelUpCard
          adventureId={id}
          version={simVersion}
          onClose={levelUp.close}
          onOpenSheet={() => { levelUp.close(); openCharacter() }}
        />
      )}
      {(talkCard || askOpen) && (
        <SceneConversation
          adventureId={id}
          card={talkCard}
          onClose={() => { setTalkCard(null); setAskOpen(false) }}
          onOpenSheet={() => { setTalkCard(null); setAskOpen(false); openNpcs() }}
        />
      )}
      {novelOpen && (
        <Suspense fallback={null}>
          <VisualNovelView adventureId={id} embedded onExit={closeNovel} onAct={actFromNovel}
            actNote={novelActBlocker({
              needsCharacter, adventureOver, coopActive: coop.active,
              turnBlocked: !queuesIntent && turnBlocked, generating,
            })}
            onTurn={() => {
              refreshAdventure({ forceActions: true })
              refreshPlayer()
              setSimVersion((value) => value + 1)
              setDockRefresh((value) => value + 1)
            }}
          />
        </Suspense>
      )}
      {mapOpen && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-sm"
          onPointerDown={(event) => {
            if (event.target === event.currentTarget) closeMap()
          }}
        >
          <div
            ref={mapDialogRef}
            role="dialog"
            aria-modal="true"
            aria-label="Mapa, locais e diário do mundo"
            tabIndex={-1}
            className="h-full min-h-0 w-full md:w-[min(72rem,calc(100%-0.5rem))] min-w-0 max-w-full overflow-x-hidden border-l border-subtle bg-canvas shadow-2xl outline-none"
          >
            <WorldMap adventure={adventure} open={mapOpen} onClose={closeMap} onTravel={travelFromMap}
              onTravelled={() => {
                refreshAdventure()
                refreshPlayer()
                setSimVersion((value) => value + 1)
                setDockRefresh((value) => value + 1)
              }}
            />
          </div>
        </div>
      )}
    </div>
  )
}

function EditActionModal({ action, onClose, onSave }) {
  const [text, setText] = useState(
    action.type === 'do' || action.type === 'say'
      ? playerDisplayText(action.type, action.text)
      : action.text,
  )
  const [saving, setSaving] = useState(false)

  const actorName = (action.actor || '').trim()
  const label = actorName
    ? (action.type === 'say' ? `${actorName} diz` : actorName)
    : ({ do: 'Você age', say: 'Você diz', story: 'Narração', start: 'Abertura', continue: 'Resposta da IA' }[
        action.type
      ] ?? action.type)

  return (
    <Modal
      title={`Editar: ${label}`}
      icon={Pencil}
      onClose={onClose}
      wide
      footer={(
        <>
          <button type="button" onClick={onClose} className={btnSecondary}>
            Cancelar
          </button>
          <button
            type="button"
            onClick={async () => {
              setSaving(true)
              await onSave(action, text)
              setSaving(false)
            }}
            disabled={saving}
            className={btnPrimary}
          >
            {saving ? 'Salvando…' : 'Salvar'}
          </button>
        </>
      )}
    >
      <Field label="Texto">
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={10}
          data-autofocus=""
          className={`${inputCls} resize-y font-serif leading-relaxed`}
        />
      </Field>
    </Modal>
  )
}
