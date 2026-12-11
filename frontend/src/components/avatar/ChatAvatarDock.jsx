// Fileira de retratos acima da cena, como no Voyage: o personagem do jogador
// primeiro, depois cada NPC presente, com barra de vida quando o motor sabe.
// Cada cartão usa o retrato principal do card (card.portrait.id) e o visual_state.
// Carregado via React.lazy. A narração PCM sai pelo primeiro NPC visível.
//
// O humor do turno vem de sheet.visual_state (e dos hints do beat). Não há
// corpo separado nem miniatura por cima de outra malha.
//
// Narração: registra UM speaker no avatarBus — o primeiro NPC visível (ou o
// jogador, sozinho em cena) fala pela cena (NarrateButton → speakNarration).
// O PCM não é lipsync. Cada retrato visível só restaura/ouve o scene_clip
// cujo source_image_id é card.portrait.id. O backend agenda; aqui não há play manual.
//
// Props:
//   adventureId  — aventura atual (busca os cards na API)
//   storyText    — último texto narrativo da IA (define quais NPCs aparecem)
//   refreshKey   — muda → refetch dos cards (ex.: drawer fechou após edição)
//   hud          — painel do motor (vida do jogador, do grupo e dos inimigos)
//   playerCardId — card do personagem do jogador (vai primeiro)
//   onOpenCard   — clique num cartão (ficha do jogador ou aba de NPCs)
//   widthClass   — largura da coluna de leitura, para alinhar com o texto
//   sceneCast    — elenco da cena (humor, postura, sentimento) vindo do SceneBackdrop
import { emotionLabel } from '../adjudicationView.js'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { useSceneClip } from '../useSceneClip.js'
import PortraitAvatar2D from './PortraitAvatar2D.jsx'
import { registerSpeaker } from './avatarBus.js'
import { mentionsNpc } from './emotionDetect.js'
import { UserRound } from 'lucide-react'
import { mergedVisual, parseSheet, visualStateOf } from './avatarMotion.js'
import { cardVitals, cardVitalState, vitalsChange, vitalsChangeText } from './castCards.js'
import './castFlash.css'
import { castCardAction, castCardLabel } from '../sceneTalk.js'
import { faceHint } from '../turnResultView.js'

// Selo da voz: as prontas pelo código (M1, F2…), um clone pelo nome.
function voiceLabel(voice, clonedNames) {
  if (!voice) return ''
  if (!voice.startsWith('cv_')) return voice
  return clonedNames[voice] || 'clone'
}

// Cartão no estilo Voyage: retrato 3:4, barra de vida quando o motor sabe a
// vida, nome em maiúsculas embaixo. O clique num NPC abre a conversa; no
// seu cartão, a ficha.
const STATUS_LABEL = { dead: 'morto', missing: 'desaparecido', injured: 'ferido' }

const BAR_TONE = { good: 'bg-green-500', low: 'bg-warn-400', foe: 'bg-danger-500' }

const FLASH_MS = 1500

// Compara a vida do cartão entre renders: dano ou cura vira um aviso curto.
function useVitalsFlash(vitals) {
  const [flash, setFlash] = useState(null)
  const beforeRef = useRef(null)
  const hp = vitals ? vitals.hp : null
  useEffect(() => {
    const before = beforeRef.current
    beforeRef.current = hp == null ? null : { hp }
    const change = vitalsChange(before, hp == null ? null : { hp })
    if (!change) {
      setFlash(null)
      return undefined
    }
    setFlash({ ...change, at: Date.now() })
    const timer = setTimeout(() => setFlash(null), FLASH_MS)
    return () => clearTimeout(timer)
  }, [hp])
  return flash
}

function DockAvatar({ adventureId, card, avatarRef, visual, voice, vitals, vitalState, isPlayer, onOpen, scene, playerCardId }) {
  const flash = useVitalsFlash(vitals)
  const status = parseSheet(card)?.status || ''
  const marked = status === 'dead' || status === 'missing' || status === 'injured'
  const caption = [emotionLabel(visual?.emotion), visual?.action].filter(Boolean).join(' · ')
  const portraitId = card.portrait?.id || ''
  const { clip } = useSceneClip({ adventureId, sourceImageId: portraitId })
  const name = card.title || 'Sem título'
  const short = name.split(',')[0].trim() || name
  // Borda: você em dourado, inimigo em vermelho, o resto pelo humor da cena.
  const ring = isPlayer
    ? 'border-accent-pri/80'
    : vitals?.tone === 'foe' ? 'border-danger-500/70' : scene?.ring || 'border-subtle'
  const tip = [
    scene ? faceHint(scene) || name : name,
    caption,
    vitals ? `Vida ${vitals.hp}/${vitals.max}` : '',
    vitalState && !marked ? vitalState.hint : '',
    marked ? STATUS_LABEL[status] : '',
    voice ? `Voz: ${voice}` : '',
  ].filter(Boolean).join(' · ')
  // Mesma regra do clique no Play: sem o id da sua ficha, nenhum cartão é "você".
  const action = castCardAction(card, playerCardId)
  const label = [castCardLabel(card, action), tip === name ? '' : tip].filter(Boolean).join('. ')
  return (
    <>
    <button
      type="button"
      onClick={onOpen ? () => onOpen(card) : undefined}
      title={action === 'talk' ? `${tip}\nClique para conversar (não gasta turno)` : tip}
      aria-label={label}
      data-cast-action={action}
      className="group flex w-[3.25rem] shrink-0 flex-col items-center gap-1 rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-accent-pri focus-visible:ring-offset-2 focus-visible:ring-offset-canvas sm:w-[4.25rem] xl:w-[4.75rem]"
    >
      <div className={`relative aspect-[3/4] w-full overflow-hidden rounded-lg border-2 bg-surface shadow-md transition group-hover:border-accent-pri ${ring} ${scene?.stepped ? 'npc-react' : ''}`}>
        <PortraitAvatar2D
          ref={avatarRef}
          imageId={portraitId}
          adventureId={adventureId}
          clip={clip}
          name={name}
          visual={visual}
          status={status}
          className="h-full w-full"
        />
        {isPlayer && (
          <span className="absolute right-0.5 top-0.5 grid h-4 w-4 place-items-center rounded-full bg-black/70 text-accent-pri" aria-hidden="true">
            <UserRound className="h-2.5 w-2.5" />
          </span>
        )}
        {flash && (
          <>
            <span key={`f${flash.at}`} className={`cast-flash cast-flash-${flash.kind}`} aria-hidden="true" />
            <span key={`n${flash.at}`} className={`cast-float cast-float-${flash.kind}`} aria-hidden="true">
              {flash.label}
            </span>
          </>
        )}
      </div>
      {vitals && (
        <span className="block h-1 w-full overflow-hidden rounded-full bg-black/60" aria-hidden="true">
          <span className={`block h-full rounded-full ${BAR_TONE[vitals.tone] || BAR_TONE.good}`} style={{ width: `${Math.round(vitals.pct * 100)}%` }} />
        </span>
      )}
      <span className="line-clamp-1 w-full text-center text-[9px] font-semibold uppercase leading-tight tracking-wide text-primary sm:line-clamp-2 sm:text-[10px]">
        {short}
      </span>
      {marked && (
        <span className="text-[9px] uppercase tracking-wide text-red-400">{STATUS_LABEL[status]}</span>
      )}
      {vitalState && !marked && (
        <span
          data-vital-state={vitalState.state}
          className={`text-center text-[9px] font-semibold uppercase leading-tight tracking-wide ${vitalState.state === 'near_death' ? 'text-amber-300' : 'text-red-400'}`}
        >
          {vitalState.label}
        </span>
      )}
    </button>
    {/* Fora do botão: o leitor de tela anuncia dano e cura sem mudar o rótulo. */}
    <span className="sr-only" role="status">{vitalsChangeText(name, flash)}</span>
    </>
  )
}

function seqMatches(visual, beatSeqs) {
  if (visual?.seq == null || !Array.isArray(beatSeqs)) return false
  return beatSeqs.some((seq) => seq != null && String(seq) === String(visual.seq))
}

export default function ChatAvatarDock({
  adventureId, storyText, refreshKey, spotlightIds = [], beatSeqs = [], visualHints = {},
  hud = null, playerCardId = '', onOpenCard, widthClass = '', sceneCast = [],
}) {
  const [cards, setCards] = useState([])
  const [clonedNames, setClonedNames] = useState({})
  const [collapsed, setCollapsed] = useState(false)
  // Refs dos retratos por card.id — o speaker do bus usa o índice 0.
  const avatarRefs = useRef(new Map())

  const reload = useCallback(async () => {
    try {
      setCards(await api.listCards(adventureId))
    } catch { /* dock é acessório — falha silenciosa */ }
  }, [adventureId])

  useEffect(() => {
    reload()
  }, [reload, refreshKey, storyText])

  const hasClone = cards.some((card) => String(card.voice || '').startsWith('cv_'))
  useEffect(() => {
    if (!hasClone) return undefined
    let cancelled = false
    api.voice.list()
      .then((data) => {
        if (cancelled) return
        setClonedNames(Object.fromEntries((data.cloned || []).map((item) => [item.id, item.name])))
      })
      .catch(() => { /* sem nomes, o selo diz "clone" */ })
    return () => { cancelled = true }
  }, [hasClone, refreshKey])

  useEffect(() => {
    const onLive = (ev) => {
      const detail = ev.detail || {}
      if (detail.adventureId !== adventureId) return
      if (detail.type !== 'portrait_ready' && detail.type !== 'card_changed') return
      reload()
    }
    const onSync = (ev) => {
      if ((ev.detail || {}).adventureId !== adventureId) return
      reload()
    }
    window.addEventListener('aidungeon-live', onLive)
    window.addEventListener('aidungeon-cards-sync', onSync)
    return () => {
      window.removeEventListener('aidungeon-live', onLive)
      window.removeEventListener('aidungeon-cards-sync', onSync)
    }
  }, [adventureId, reload])

  const spotlight = new Set(spotlightIds.filter(Boolean))
  // Quem a cena pôs no quadro (humor, postura, sentimento), por id do card.
  const sceneById = new Map((Array.isArray(sceneCast) ? sceneCast : [])
    .filter((npc) => npc?.id)
    .map((npc) => [npc.id, npc]))
  // Como no Voyage: o seu personagem primeiro, depois quem está na cena.
  const isPlayerCard = (card) => (playerCardId ? card.id === playerCardId : Boolean(card.player_username))
  const present = cards.filter((card) => {
    if (card.type !== 'character') return false
    if (isPlayerCard(card) || sceneById.has(card.id)) return true
    const visual = mergedVisual(card, visualHints) || visualStateOf(card)
    if (spotlight.has(card.id) || seqMatches(visual, beatSeqs)) return true
    return mentionsNpc(storyText, [card.title, ...(card.triggers || [])])
  }).sort((a, b) => Number(isPlayerCard(b)) - Number(isPlayerCard(a)))

  // Um speaker por dock: a narração sai pelo primeiro NPC da cena; o seu
  // cartão (que vem primeiro) só fala quando não há mais ninguém. O registro é
  // estável — lê o Map de refs na hora.
  const voiceId = (present.find((card) => !isPlayerCard(card)) || present[0])?.id || null
  useEffect(() => {
    if (!voiceId) return undefined
    return registerSpeaker({
      speak: (args) => avatarRefs.current.get(voiceId)?.speak(args),
      stop: () => avatarRefs.current.get(voiceId)?.stop(),
    })
  }, [voiceId])

  if (present.length === 0) return null

  return (
    <aside
      aria-label="Quem está na cena"
      className="play-portrait-rail z-20 w-full min-w-0 shrink-0 border-b border-subtle/60 bg-canvas px-3 py-2"
    >
      <div className={`mx-auto flex w-full min-w-0 items-start gap-2 ${widthClass || 'max-w-[880px]'}`}>
        {!collapsed && (
          <div className="flex min-w-0 flex-1 items-start gap-2 overflow-x-auto overscroll-x-contain pb-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            {present.map((c) => (
              <DockAvatar
                key={c.id}
                adventureId={adventureId}
                card={c}
                voice={voiceLabel(c.voice, clonedNames)}
                visual={mergedVisual(c, visualHints)}
                vitals={cardVitals(c, hud, playerCardId)}
                vitalState={cardVitalState(c, hud, playerCardId)}
                isPlayer={isPlayerCard(c)}
                playerCardId={playerCardId}
                onOpen={onOpenCard}
                scene={sceneById.get(c.id)}
                avatarRef={(el) => {
                  if (el) avatarRefs.current.set(c.id, el)
                  else avatarRefs.current.delete(c.id)
                }}
              />
            ))}
          </div>
        )}
        <button
          type="button"
          onClick={() => setCollapsed((c) => !c)}
          aria-expanded={!collapsed}
          title={collapsed ? 'Mostrar quem está na cena' : 'Esconder os retratos'}
          className={`shrink-0 rounded-full border border-subtle bg-surface px-2.5 py-1 text-[10px] text-secondary transition hover:text-primary ${collapsed ? '' : 'self-center'}`}
        >
          {collapsed ? `Retratos (${present.length})` : 'Ocultar'}
        </button>
      </div>
    </aside>
  )
}
