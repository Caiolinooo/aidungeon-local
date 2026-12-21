// Bloco individual do feed da história.
//
// Tipos (contrato Action.type):
//   start / continue / story → prosa corrida (story = narração injetada, itálico sutil)
//   do                     → rótulo "You" (ou o actor) + blockquote
//   say                    → "You say" / "{actor} says" + blockquote com aspas
//   see                    → card de mídia (ação "See"): action.image = {id, url, prompt, media_type?}
// Hover revela o botão Edit nas ações do jogador. Narração (start, continue,
// story) tem o menu "…": Copiar, Ouvir, Editar e "Conversar com <nome>"; o
// nome de quem fala também abre a conversa quando é um NPC da aventura.
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api.js'
import Modal from './Modal.jsx'
import { btnRow } from './modalUi.jsx'
import { useToast } from './Toast.jsx'
import ClipActions from './ClipActions.jsx'
import { useSceneClip } from './useSceneClip.js'
import {
  clipVideoDomProps,
  isVideoMedia,
  mediaDownloadName,
  motionPrompt,
  prefersReducedMotion,
} from '../sceneClip.js'
import { playerDisplayText } from '../utils.js'
import { speakNarration, stopNarration } from './avatar/avatarBus.js'
import { createPcmPlayer, readAhead, readPcm16Wav } from '../pcmStream.js'
import {
  currentLiveAction,
  LIVE_EVENT as LIVE_NARRATION,
  STOP_EVENT as STOP_LIVE_NARRATION,
} from '../liveNarration.js'
import { emotionForLine, splitNarration } from '../ttsText.js'
import { loosenProse, proseBlocks } from '../prose.js'
import { Copy, Download, Edit2, Volume2, Square, Loader2, Eye, EyeOff, Film, Image as ImageIcon, MessageCircle } from 'lucide-react'
import TurnMenu from './TurnMenu.jsx'
import { shortName, speakerCard, turnMenuItems, turnTalkCards } from './feedTalk.js'

// O menu "…" pede ao NarrateButton deste trecho para falar ou parar.
const NARRATE_TOGGLE = 'aidl:narrate-toggle'

// Trechos para falar, na ordem: o narrador (voice null, o back usa a voz do
// narrador de agora) e as falas dos NPCs com voz no card. Sem o plano, a
// narração inteira sai na voz do narrador, como antes.
async function narrationParts(text, adventureId, signal) {
  let segments = [{ text, voice: null, emotion: null }]
  try {
    const plan = await api.voice.plan(text, adventureId, { signal })
    if (Array.isArray(plan?.segments) && plan.segments.length) segments = plan.segments
  } catch (err) {
    if (err?.name === 'AbortError') throw err
  }
  // O servidor de voz já fala em trechos de poucas frases dentro de cada
  // pedido; cada pedido novo recarrega o modelo (~2 s) e o servidor para em
  // 90 s. 1200 caracteres ficam longe desse limite.
  return segments.flatMap((segment) => splitNarration(segment.text, PART_CHARS).map((part) => ({
    text: part,
    voice: segment.voice || null,
    emotion: segment.emotion || emotionForLine(part),
    // Velocidade da voz do mundo deste NPC; o narrador fala em 1.
    speed: segment.voice ? segment.speed || 1 : 1,
  })))
}

const PART_CHARS = 1200

function playerLabel(type, actor) {
  const name = (actor || '').trim()
  if (!name) {
    if (type === 'say') return 'Você diz'
    if (type === 'story') return 'Narração'
    return 'Você age'
  }
  if (type === 'say') return `${name} diz`
  return name
}

// playerDisplayText tira o wrapper "\n> You ...\n". Se o texto ainda veio
// como "\n> {actor} ...\n", tira o prefixo aqui — o corpo continua sem o wrapper.
function playerBody(type, text, actor) {
  const base = playerDisplayText(type, text)
  const name = (actor || '').trim()
  if (!name) return base
  let t = base.trim()
  if (!t.startsWith('>')) return base
  t = t.replace(/^>\s*/, '')
  const who = `(?:You|${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`
  if (type === 'do') {
    const m = t.match(new RegExp(`^${who}\\s+([\\s\\S]*)$`, 'i'))
    if (m) return m[1].trim()
  } else if (type === 'say') {
    const quoted = t.match(new RegExp(`^${who}\\s+(?:say|says|diz)\\s+["“]([\\s\\S]*)["”]\\s*$`, 'i'))
    if (quoted) return quoted[1].trim()
    const plain = t.match(new RegExp(`^${who}\\s+(?:say|says|diz)\\s+([\\s\\S]*)$`, 'i'))
    if (plain) return plain[1].trim().replace(/^["“]|["”]$/g, '')
  }
  return base
}

export default function FeedItem({
  action, onEdit, disabled, isLatest = false, adventureId = '', speakers = [],
  talkCards = [], onTalk = null,
}) {
  const toast = useToast()
  const { type, text, edited_at } = action
  const actor = (action.actor || '').trim()
  const isPlayer = type === 'do' || type === 'say'
  const isSee = type === 'see'
  const isProse = !isPlayer && !isSee
  // do/say vêm formatados do backend ("\n> You ...\n") — exibe sem o wrapper
  const display = isPlayer ? playerBody(type, text, actor) : text
  const shown = isPlayer || isSee ? display : loosenProse(text)
  const [narrating, setNarrating] = useState(false)
  const blocks = useMemo(() => (isProse ? proseBlocks(text, speakers) : []), [isProse, text, speakers])
  const talkable = onTalk ? talkCards : []
  const menuItems = isProse
    ? turnMenuItems({ narrating, canEdit: !disabled, talkCards: turnTalkCards(blocks, talkable) })
    : []

  const onMenu = async (item) => {
    if (item.card) {
      onTalk?.(item.card)
    } else if (item.id === 'edit') {
      onEdit(action)
    } else if (item.id === 'listen') {
      window.dispatchEvent(new CustomEvent(NARRATE_TOGGLE, { detail: { actionId: action.id } }))
    } else if (item.id === 'copy') {
      try {
        await navigator.clipboard.writeText(shown || '')
        toast('Texto copiado.', 'ok')
      } catch {
        toast('Não foi possível copiar o texto.')
      }
    }
  }

  return (
    <div
      id={`action-${action.id}`}
      data-latest={isLatest ? 'true' : undefined}
      className="group relative px-1 py-1"
    >
      {isProse ? (
        <TurnMenu items={menuItems} onSelect={onMenu} narrating={narrating} />
      ) : !isSee && (
        <button
          onClick={() => onEdit(action)}
          disabled={disabled}
          title="Editar ação"
          className="absolute right-2 top-1 flex items-center gap-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-xs text-secondary hover:text-primary hover:bg-elevated transition disabled:opacity-40 max-sm:inline-flex sm:hidden sm:group-hover:inline-flex"
        >
          <Edit2 className="w-3 h-3" />
          <span>Editar</span>
        </button>
      )}

      {isProse && (
        <NarrateButton
          text={display}
          actionId={action.id}
          adventureId={adventureId}
          onActiveChange={setNarrating}
        />
      )}


      {isSee ? (
        <SeeImageCard action={action} adventureId={adventureId} onEdit={onEdit} disabled={disabled} />
      ) : isPlayer ? (
        <blockquote className="border-l border-accent-pri/35 pl-4">
          <div className="mb-1.5 font-sans text-[10px] font-semibold uppercase tracking-[0.22em] text-accent-pri">
            {playerLabel(type, actor)}
          </div>
          <p className="whitespace-pre-wrap font-prose text-primary">
            {type === 'say' ? `“${display}”` : display}
          </p>
        </blockquote>
      ) : (
        <StoryProse blocks={blocks} muted={type === 'story'} fallback={shown} talkCards={talkable} onTalk={onTalk} />
      )}

      {edited_at && (
        <div className="mt-1 text-[10px] uppercase tracking-wide text-muted">editado</div>
      )}
    </div>
  )
}

// Narração no estilo Voyage: parágrafo corrido e, nas falas, o nome de quem
// fala em destaque com a fala em itálico ao lado de uma linha fina.
// Quando quem fala é um NPC da aventura, o nome é um botão que abre a conversa
// particular com ele (a mesma do clique no retrato; não gasta turno).
function StoryProse({ blocks, muted, fallback, talkCards = [], onTalk = null }) {
  if (blocks.length === 0) {
    return <p className="whitespace-pre-wrap font-prose text-primary">{fallback}</p>
  }
  return (
    <div className={`flex flex-col gap-4 font-prose ${muted ? 'italic text-secondary' : 'text-primary'}`}>
      {blocks.map((block, index) => (
        block.kind === 'dialogue' ? (
          <div key={index} className="border-l-2 border-warn-400/60 pl-4">
            {index === 0 && <MenuGutter />}
            {block.speaker && (
              <SpeakerLabel
                speaker={block.speaker}
                card={onTalk ? speakerCard(block.speaker, talkCards) : null}
                onTalk={onTalk}
              />
            )}
            <p className="whitespace-pre-wrap italic">{block.text}</p>
          </div>
        ) : (
          <p key={index} className="whitespace-pre-wrap">{index === 0 && <MenuGutter />}{block.text}</p>
        )
      ))}
    </div>
  )
}

// No celular o botão "…" fica sempre à vista no canto: a primeira linha do
// texto contorna o espaço dele em vez de passar por baixo.
function MenuGutter() {
  return <span aria-hidden="true" className="float-right h-8 w-11 sm:hidden" />
}

function SpeakerLabel({ speaker, card, onTalk }) {
  const cls = 'mb-1 font-sans text-[11px] font-bold uppercase not-italic tracking-[0.16em] text-warn-300'
  if (!card) return <div className={cls}>{speaker}</div>
  const name = shortName(card.title) || speaker
  return (
    <button
      type="button"
      onClick={() => onTalk(card)}
      title={`Conversar com ${name} (não gasta turno)`}
      aria-label={`${speaker}. Conversar com ${name}, sem gastar turno`}
      className={`${cls} -ml-1 flex min-h-8 items-center gap-1.5 rounded px-1 text-left underline-offset-4 transition hover:text-warn-200 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-pri`}
    >
      <span>{speaker}</span>
      <MessageCircle className="h-3 w-3 shrink-0 opacity-70" aria-hidden="true" />
    </button>
  )
}

function abortError() {
  const err = new Error('Aborted')
  err.name = 'AbortError'
  return err
}

// Botão 🔊 das entradas narrativas da IA. O texto vai em pedaços de 4096
// caracteres (teto da API): cada um é um WAV PCM. No player local, a síntese
// do pedaço seguinte começa quando o corpo WAV atual acabou e o áudio ainda
// toca — no máximo uma síntese OmniVoice. O avatar segura o Response até o
// fim da fala; começar o próximo antes disso abriria duas sínteses, então o
// dock continua em série. `playing` começa no primeiro bloco.
// Clique durante loading/play = stop.
function NarrateButton({ text, actionId, adventureId = '', onActiveChange = null }) {
  const toast = useToast()
  const [state, setState] = useState('idle') // idle | loading | playing
  const stateRef = useRef(state)
  stateRef.current = state
  useEffect(() => {
    onActiveChange?.(state !== 'idle')
  }, [state, onActiveChange])
  const playerRef = useRef(null)
  // true enquanto a fala está a cargo do avatar (stop delegado ao bus).
  const viaAvatarRef = useRef(false)
  // Incrementar invalida o loop de pedaços em andamento (stop / unmount).
  const tokenRef = useRef(0)
  // Um AbortController por narração: para o fetch, o player e o avatar.
  const requestControllerRef = useRef(null)
  // Próximo WAV já pedido enquanto o atual ainda toca. stop cancela o corpo.
  const preloadRef = useRef(null)
  // A voz ao vivo do turno (Play) está tocando esta ação.
  const liveRef = useRef(false)

  const cancelPreload = () => {
    const pending = preloadRef.current
    preloadRef.current = null
    if (pending && typeof pending.then === 'function') {
      pending.then((res) => {
        try { res?.body?.cancel() } catch { /* corpo já fechado */ }
      }).catch(() => {})
    }
  }

  const stop = () => {
    if (liveRef.current) {
      liveRef.current = false
      window.dispatchEvent(new CustomEvent(STOP_LIVE_NARRATION))
    }
    tokenRef.current += 1
    requestControllerRef.current?.abort()
    cancelPreload()
    playerRef.current?.stop()
    playerRef.current = null
    if (viaAvatarRef.current) {
      viaAvatarRef.current = false
      stopNarration()
    }
    setState('idle')
  }

  // Sem áudio/fala pendurados após o unmount (ex.: undo remove a entrada
  // tocando).
  useEffect(() => {
    return () => {
      tokenRef.current += 1
      requestControllerRef.current?.abort()
      cancelPreload()
      playerRef.current?.stop()
      if (viaAvatarRef.current) stopNarration()
    }
  }, [])

  // Devolve a espera do fim do áudio. O corpo WAV já terminou: o chamador
  // pode abrir a síntese seguinte sem uma segunda carga OmniVoice.
  const playPcm = async (response, signal, onFirstSample, speed = 1) => {
    let resolveEnded
    const ended = new Promise((resolve) => {
      resolveEnded = resolve
    })
    const player = createPcmPlayer({ onEnded: resolveEnded, speed })
    playerRef.current = player
    let noted = false
    const release = async () => {
      try {
        await ended
      } finally {
        if (playerRef.current === player) {
          player.stop()
          playerRef.current = null
        }
      }
      if (signal.aborted) throw abortError()
    }
    try {
      await readPcm16Wav(response, {
        onFormat: (fmt) => player.start(fmt.sampleRate),
        onSamples: (pcm) => {
          if (!noted) {
            noted = true
            onFirstSample?.()
          }
          player.write(pcm)
        },
      })
      if (signal.aborted) throw abortError()
      player.finish()
      return release
    } catch (err) {
      player.stop()
      if (playerRef.current === player) playerRef.current = null
      throw err
    }
  }

  const play = async () => {
    // A narração ao vivo do turno para: este botão fala do começo.
    liveRef.current = false
    window.dispatchEvent(new CustomEvent(STOP_LIVE_NARRATION))
    tokenRef.current += 1
    cancelPreload()
    requestControllerRef.current?.abort()
    playerRef.current?.stop()
    if (viaAvatarRef.current) {
      viaAvatarRef.current = false
      stopNarration()
    }
    const controller = new AbortController()
    requestControllerRef.current = controller
    const token = tokenRef.current
    const alive = () => tokenRef.current === token
    setState('loading')
    try {
      const parts = await narrationParts(text, adventureId, controller.signal)
      if (!alive()) return
      if (parts.length === 0) {
        setState('idle')
        return
      }
      let useAvatar = null
      let prefetched = null
      const request = (part) => api.voice.ttsStream(part.text, part.voice, {
        emotion: part.emotion,
        adventureId,
        signal: controller.signal,
      })
      for (let i = 0; i < parts.length; i++) {
        if (!alive()) return
        const response = prefetched ? await prefetched : await request(parts[i])
        prefetched = null
        preloadRef.current = null
        // O próximo pedaço já entra na fila do servidor de voz, que gera um
        // de cada vez: fica pronto enquanto este toca.
        if (i + 1 < parts.length && alive()) {
          prefetched = request(parts[i + 1]).then(readAhead)
          prefetched.catch(() => {})
          preloadRef.current = prefetched
        }
        if (!alive()) {
          try { await response.body?.cancel() } catch { /* corpo já fechado */ }
          return
        }
        const last = i === parts.length - 1
        const finish = last
          ? () => {
              if (alive()) stop()
            }
          : undefined
        const onFirstSample = () => {
          if (alive()) setState('playing')
        }
        if (useAvatar !== false) {
          const playback = speakNarration({
            response,
            signal: controller.signal,
            text: parts[i].text,
            interrupt: i === 0,
            onended: finish,
            onFirstSample,
            speed: parts[i].speed,
          })
          if (playback) {
            useAvatar = true
            viaAvatarRef.current = true
            await playback
            if (!alive()) return
            continue
          }
          useAvatar = false
          viaAvatarRef.current = false
        }
        const release = await playPcm(response, controller.signal, onFirstSample, parts[i].speed)
        await release()
        if (!alive()) return
      }
      if (alive()) setState('idle')
    } catch (e) {
      if (!alive()) return
      stop()
      if (e?.name !== 'AbortError') toast(e.message)
    }
  }

  useEffect(() => {
    const onLive = (event) => {
      if (String(event.detail?.actionId) !== String(actionId)) return
      const active = Boolean(event.detail?.active)
      if (!active && !liveRef.current) return
      liveRef.current = active
      setState(active ? 'playing' : 'idle')
    }
    window.addEventListener(LIVE_NARRATION, onLive)
    // Recriado no meio da fala (a lista recarrega no fim do turno).
    if (actionId != null && String(currentLiveAction()) === String(actionId)) {
      liveRef.current = true
      setState('playing')
    }
    return () => window.removeEventListener(LIVE_NARRATION, onLive)
  }, [actionId])

  useEffect(() => {
    const onAutoNarrate = (event) => {
      if (String(event.detail?.actionId) === String(actionId)) play()
    }
    // "Ouvir" / "Parar de ouvir" do menu "…" deste trecho.
    const onToggle = (event) => {
      if (String(event.detail?.actionId) !== String(actionId)) return
      if (stateRef.current === 'idle') play()
      else stop()
    }
    window.addEventListener('aidl:auto-narrate', onAutoNarrate)
    window.addEventListener(NARRATE_TOGGLE, onToggle)
    return () => {
      window.removeEventListener('aidl:auto-narrate', onAutoNarrate)
      window.removeEventListener(NARRATE_TOGGLE, onToggle)
    }
  }, [actionId, text])

  return (
    <button
      onClick={state === 'idle' ? play : stop}
      title={state === 'idle' ? 'Narrar em voz alta' : 'Parar narração'}
      aria-label={state === 'idle' ? 'Narrar em voz alta' : 'Parar narração'}
      className={`absolute right-16 top-2 flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition ${
        state === 'playing'
          ? 'inline-flex border-warn-500/50 bg-warn-500/15 text-warn-300'
          : state === 'loading'
            ? 'inline-flex border-accent-pri/50 bg-accent-pri/15 text-accent-pri'
            : 'hidden border-subtle bg-surface text-secondary hover:text-primary hover:bg-elevated sm:group-hover:inline-flex'
      }`}
    >
      {state === 'loading' ? (
        <>
          <Loader2 className="w-3.5 h-3.5 animate-spin text-accent-pri" />
          <span className="text-[10px] font-medium">Voz…</span>
        </>
      ) : state === 'playing' ? (
        <>
          <Square className="w-3 h-3 fill-current text-warn-400" />
          <span className="text-[10px] font-medium">Falando</span>
        </>
      ) : (
        <Volume2 className="w-3.5 h-3.5" />
      )}
    </button>
  )
}

// Card de imagem da ação "See": lazy-load via IntersectionObserver (fetch
// autenticado → blob → objectURL, pois <img> não envia o header Bearer).
// objectURL é revogado no unmount. Clique abre a imagem em tamanho full (Modal).
function HiddenImageNotice({ onShow, tall = false }) {
  return (
    <button
      type="button"
      onClick={onShow}
      className={`flex w-full flex-col items-center justify-center gap-2 rounded-lg border border-subtle bg-elevated/60 px-4 text-center text-sm text-muted ${
        tall ? 'min-h-[50vh]' : 'h-48'
      }`}
    >
      <Eye className="h-5 w-5" aria-hidden="true" />
      <span>Imagem oculta — clique para mostrar</span>
    </button>
  )
}

const mediaAction = 'inline-flex min-h-8 min-w-8 items-center justify-center gap-1.5 rounded-md border border-subtle bg-elevated px-2 text-xs text-secondary transition hover:text-primary disabled:opacity-40'

function SeeImageCard({ action, adventureId = '', onEdit, disabled }) {
  const toast = useToast()
  const image = action.image
  const [objUrl, setObjUrl] = useState(null)
  const [failed, setFailed] = useState(false)
  const [fullOpen, setFullOpen] = useState(false)
  const [copied, setCopiado] = useState(false)
  const [concealed, setConcealed] = useState(false)
  const holderRef = useRef(null)
  const sourceVideo = isVideoMedia(image?.media_type)
  const sceneClip = useSceneClip({
    adventureId,
    sourceImageId: !sourceVideo && image?.id ? image.id : '',
    prompt: motionPrompt({ caption: image?.prompt || action.text || '' }),
    toast,
  })

  useEffect(() => {
    setConcealed(false)
  }, [image?.id])

  useEffect(() => {
    if (!image?.id) return undefined
    let cancelled = false
    let url = null
    setFailed(false)
    setObjUrl(null)

    const load = async () => {
      try {
        const blob = await api.fetchImageBlob(image.id)
        if (cancelled) return
        url = URL.createObjectURL(blob)
        if (cancelled) {
          URL.revokeObjectURL(url)
          url = null
          return
        }
        setObjUrl(url)
      } catch {
        if (!cancelled) setFailed(true)
      }
    }

    // Lazy: só baixa quando o card se aproxima da viewport.
    const el = holderRef.current
    if (!el || !('IntersectionObserver' in window)) {
      load()
    } else {
      const obs = new IntersectionObserver(
        (entries) => {
          if (entries.some((e) => e.isIntersecting)) {
            obs.disconnect()
            load()
          }
        },
        { rootMargin: '300px' },
      )
      obs.observe(el)
      return () => {
        cancelled = true
        obs.disconnect()
        if (url) URL.revokeObjectURL(url)
      }
    }
    return () => {
      cancelled = true
      if (url) URL.revokeObjectURL(url)
    }
  }, [image?.id])

  const captionSource = action.text || image?.prompt || ''
  const rawPrompt = image?.prompt || action.text || ''
  const displayCaption = captionSource
    .split(/\s+BREAK\s+/i)[0]
    .replace(/^\s*>\s*(?:You(?:\s+say)?\s+)?/i, '')
    .replace(/\s*,\s*people present:.*$/i, '')
    .replace(/\s*,\s*exact likeness.*$/i, '')
    .replace(/\s*,\s*wide shot of that action.*$/i, '')
    .trim() || captionSource

  const playingClip = !sourceVideo && sceneClip.showVideo && Boolean(sceneClip.clip?.url)
  const frameIsVideo = sourceVideo || playingClip
  const frameUrl = playingClip ? sceneClip.clip.url : objUrl
  const videoProps = clipVideoDomProps({ reducedMotion: prefersReducedMotion() })
  const stillName = mediaDownloadName(image?.id || action.id, image?.media_type)
  const failedCopy = failed || !image?.id
    ? (sourceVideo ? 'Não foi possível carregar o vídeo.' : 'Não foi possível carregar a imagem.')
    : (sourceVideo ? 'Carregando o vídeo…' : 'Carregando a ilustração…')

  const copyPrompt = async () => {
    if (!rawPrompt) return
    try {
      await navigator.clipboard.writeText(rawPrompt)
      setCopiado(true)
      toast('Prompt da imagem copiado.', 'ok')
      setTimeout(() => setCopiado(false), 2000)
    } catch {
      toast('Não foi possível copiar o prompt.')
    }
  }

  return (
    <figure ref={holderRef} className="play-illustration grid items-center gap-3 overflow-hidden rounded-xl border border-subtle bg-surface/80 p-2 font-sans">
      <div className="relative min-w-0">
        {concealed ? (
          <HiddenImageNotice onShow={() => setConcealed(false)} />
        ) : frameIsVideo ? (
          <>
            <div className="play-media-frame overflow-hidden rounded-lg border border-subtle bg-black">
              {frameUrl ? (
                <video
                  key={playingClip ? sceneClip.clip.id : image?.id}
                  src={frameUrl}
                  {...videoProps}
                  onError={playingClip ? sceneClip.failPlayback : undefined}
                  className="play-media h-auto w-full bg-black object-contain"
                />
              ) : (
                <div className="flex h-48 items-center justify-center text-sm text-muted">
                  {failedCopy}
                </div>
              )}
            </div>
            {frameUrl && (
              <button
                type="button"
                onClick={() => setConcealed(true)}
                aria-label="Ocultar vídeo"
                title="Ocultar vídeo"
                className="absolute right-2 top-2 rounded-md border border-subtle bg-surface/90 p-1.5 text-secondary hover:text-primary"
              >
                <EyeOff className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </>
        ) : (
          <>
            <button
              type="button"
              onClick={() => objUrl && setFullOpen(true)}
              title={objUrl ? 'Abrir em tamanho cheio' : undefined}
              className="block w-full cursor-zoom-in overflow-hidden rounded-lg border border-subtle bg-elevated/60"
            >
              {objUrl ? (
                <img src={objUrl} alt={displayCaption || 'Ilustração da cena'} className="play-media h-auto w-full bg-black object-contain" />
              ) : (
                <div className="flex h-48 items-center justify-center text-sm text-muted">
                  {failedCopy}
                </div>
              )}
            </button>
            {objUrl && (
              <button
                type="button"
                onClick={() => setConcealed(true)}
                aria-label="Ocultar imagem"
                title="Ocultar imagem"
                className="absolute right-2 top-2 rounded-md border border-subtle bg-surface/90 p-1.5 text-secondary hover:text-primary"
              >
                <EyeOff className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </>
        )}
      </div>
      <figcaption className="flex min-w-0 flex-col gap-2">
        {displayCaption && (
          <p className="line-clamp-3 break-words font-prose text-sm italic leading-snug text-primary" title={displayCaption}>
            {displayCaption}
          </p>
        )}
        <div className="play-illustration-actions flex flex-wrap items-center gap-1.5">
          {rawPrompt && (
            <button
              type="button"
              onClick={copyPrompt}
              title={copied ? 'Copiado' : 'Copiar prompt'}
              aria-label={copied ? 'Copiado' : 'Copiar prompt'}
              className={mediaAction}
            >
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{copied ? 'Copiado' : 'Copiar prompt'}</span>
            </button>
          )}
          {objUrl && (
            <a
              href={objUrl}
              download={stillName}
              title={sourceVideo ? 'Baixar MP4' : 'Salvar PNG'}
              aria-label={sourceVideo ? 'Baixar MP4' : 'Salvar PNG'}
              className={mediaAction}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{sourceVideo ? 'Baixar MP4' : 'Salvar PNG'}</span>
            </a>
          )}
          <button type="button" onClick={() => onEdit(action)} disabled={disabled} className={mediaAction} title="Editar ação" aria-label="Editar ação">
            <Edit2 className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Editar</span>
          </button>
        </div>
        {image?.id && adventureId && !sourceVideo && (
          <ClipActions
            pending={sceneClip.pending}
            hasClip={Boolean(sceneClip.clip?.url)}
            showingVideo={sceneClip.showVideo}
            downloadHref={sceneClip.clip?.url || ''}
            downloadName={mediaDownloadName(sceneClip.clip?.id, sceneClip.clip?.mediaType || 'video/mp4', { prefix: 'clip' })}
            onStart={sceneClip.start}
            onCancel={sceneClip.cancel}
            onShowImage={sceneClip.showImage}
            onShowClip={sceneClip.showClip}
          />
        )}
      </figcaption>

      {fullOpen && frameUrl && (
        <Modal
          title={frameIsVideo ? 'Clipe da cena' : 'Ilustração da cena'}
          icon={frameIsVideo ? Film : ImageIcon}
          onClose={() => setFullOpen(false)}
          wide
        >
          {concealed ? (
            <HiddenImageNotice onShow={() => setConcealed(false)} tall />
          ) : frameIsVideo ? (
            <video
              key={playingClip ? sceneClip.clip.id : image?.id}
              src={frameUrl}
              {...videoProps}
              onError={playingClip ? sceneClip.failPlayback : undefined}
              className="h-auto max-h-[min(75dvh,var(--app-height,100dvh))] w-full rounded-lg bg-black object-contain"
            />
          ) : (
            <div className="relative">
              <img src={objUrl} alt={displayCaption || 'Ilustração da cena'} className="h-auto max-h-[min(75dvh,var(--app-height,100dvh))] w-full rounded-lg bg-black object-contain" />
              <button
                type="button"
                onClick={() => setConcealed(true)}
                aria-label="Ocultar imagem"
                title="Ocultar imagem"
                className="absolute right-2 top-2 rounded-md border border-subtle bg-surface/90 p-1.5 text-secondary hover:text-primary"
              >
                <EyeOff className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          )}
          {rawPrompt && (
            <div className="mt-3 flex items-center justify-between gap-3 rounded-lg border border-subtle bg-surface/60 p-3">
              <p className="text-xs italic text-secondary">{displayCaption}</p>
              <button
                type="button"
                onClick={copyPrompt}
                className={btnRow}
              >
                {copied ? 'Copiado' : 'Copiar prompt'}
              </button>
            </div>
          )}
        </Modal>
      )}
    </figure>
  )
}
