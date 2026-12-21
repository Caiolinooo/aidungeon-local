// Cena ao lado da narrativa ou acima dela em telas estreitas.
//
// POST /scene devolve o lugar (card type=location), o clima lido do texto
// e os NPCs mencionados, com o retrato de cada um. A pintura do fundo é um
// job: enquanto status=pending este componente consulta de novo. O retrato
// que ainda não existe entra na fila de portraits no mesmo pedido.
//
// A faixa reage à ação do jogador (flash + a frase, e o NPC citado dá um
// passo) e ao clima (noite, fogo, chuva…) via filtro sobre a pintura.
// O feed em si fica no fundo sólido da página: a imagem não atravessa a prosa.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Maximize2 } from 'lucide-react'
import Modal from './Modal.jsx'
import { api } from '../api.js'
import { playerDisplayText } from '../utils.js'
import { useToast } from './Toast.jsx'
import ClipActions from './ClipActions.jsx'
import { useSceneClip } from './useSceneClip.js'
import { clipVideoDomProps, mediaDownloadName, motionPrompt, prefersReducedMotion } from '../sceneClip.js'
import { STANCE_LABEL } from './drawer/npcBondView.js'
import { feelingText } from './sceneEnvView.js'
import { SceneArtChip, SceneArtStrip, useSceneArt } from './SceneArtVersions.jsx'

const MOOD_RING = {
  happy: 'border-warn-300',
  sad: 'border-info',
  angry: 'border-danger-500',
  fear: 'border-accent-pri',
  love: 'border-accent-gld',
}

const ATMOSPHERE_FILTER = {
  night: 'brightness-75',
  day: 'brightness-110',
  rain: 'saturate-150 hue-rotate-15',
  fire: 'sepia brightness-110',
  snow: 'brightness-125 saturate-50',
  blood: 'contrast-125 saturate-150',
}

function namedIn(text, title) {
  if (!text || !title) return false
  return text.toLowerCase().includes(title.trim().toLowerCase())
}

export default function SceneBackdrop({
  adventureId,
  storyText,
  refreshKey,
  generating,
  playerAction,
  onSceneChange,
}) {
  const [scene, setScene] = useState(null)
  const [urls, setUrls] = useState({})
  const urlsRef = useRef([])
  const lastSyncRef = useRef(0)
  const [reacting, setReacting] = useState(false)
  const [line, setLine] = useState('')
  const toast = useToast()
  const sourceImageId = scene?.backdrop?.image?.id || ''
  const sceneClip = useSceneClip({
    adventureId,
    sourceImageId,
    prompt: motionPrompt({
      place: scene?.location && scene.location !== 'the current scene' ? scene.location : '',
      atmosphere: scene?.atmosphere || '',
      caption: scene?.backdrop?.image?.prompt || '',
      story: storyText || '',
    }),
    toast,
  })
  // Versões da pintura desta cena: escolher, gerar outra, voltar à anterior.
  const resyncScene = useCallback(() => {
    if (!adventureId) return
    lastSyncRef.current = Date.now()
    api.syncScene(adventureId).then((next) => setScene(next)).catch(() => {})
  }, [adventureId])
  const sceneArt = useSceneArt({
    adventureId,
    signature: sourceImageId ? scene?.signature || '' : '',
    onChanged: resyncScene,
    toast,
  })
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    if (!adventureId || generating) return undefined
    let dead = false
    let timer = 0

    const started = Date.now()
    const tick = async () => {
      const now = Date.now()
      if (now - lastSyncRef.current < 500) {
        timer = window.setTimeout(tick, 4000)
        return
      }
      lastSyncRef.current = now
      try {
        const next = await api.syncScene(adventureId)
        if (dead) return
        setScene(next)
        const waiting = next.backdrop?.status === 'pending'
          || (next.cast || []).some((npc) => !npc.portrait)
        // O passe dos NPCs grava o card uns segundos depois da resposta.
        const settling = Date.now() - started < 20000
        if (waiting || settling) timer = window.setTimeout(tick, 4000)
      } catch {
        // cena é acessória — o feed continua sem o fundo
      }
    }
    tick()
    return () => {
      dead = true
      window.clearTimeout(timer)
    }
  }, [adventureId, storyText, refreshKey, generating])

  // Fundo e retrato prontos: um sync, sem esperar o poll de 4s. O poll segue como fallback.
  useEffect(() => {
    if (!adventureId) return undefined
    const onLive = (ev) => {
      const detail = ev.detail || {}
      if (detail.adventureId !== adventureId) return
      if (detail.type !== 'backdrop_ready' && detail.type !== 'portrait_ready') return
      const now = Date.now()
      if (now - lastSyncRef.current < 500) return
      lastSyncRef.current = now
      api.syncScene(adventureId).then((next) => setScene(next)).catch(() => {})
    }
    const onSync = (ev) => {
      if ((ev.detail || {}).adventureId !== adventureId) return
      const now = Date.now()
      if (now - lastSyncRef.current < 500) return
      lastSyncRef.current = now
      api.syncScene(adventureId).then((next) => setScene(next)).catch(() => {})
    }
    window.addEventListener('aidungeon-live', onLive)
    window.addEventListener('aidungeon-cards-sync', onSync)
    return () => {
      window.removeEventListener('aidungeon-live', onLive)
      window.removeEventListener('aidungeon-cards-sync', onSync)
    }
  }, [adventureId])

  // Ação do jogador: a faixa pisca, a frase aparece, o NPC citado reage.
  useEffect(() => {
    if (!playerAction) return undefined
    const shown = playerDisplayText(playerAction.type, playerAction.text)
    setLine(playerAction.type === 'say' ? `“${shown}”` : shown)
    setReacting(true)
    const timer = window.setTimeout(() => {
      setReacting(false)
      setLine('')
    }, 2800)
    return () => window.clearTimeout(timer)
  }, [playerAction?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  // Retratos e fundo precisam de fetch autenticado (<img> não manda o Bearer).
  // O local e os NPCs aparecem na barra da cena (Play → MiniHud); aqui fica a pintura.
  useEffect(() => {
    if (!scene) return
    const place = scene.location && scene.location !== 'the current scene' ? scene.location : ''
    const said = playerAction ? playerDisplayText(playerAction.type, playerAction.text) : ''
    onSceneChange?.({
      location: place,
      atmosphere: scene.atmosphere || '',
      backdrop: scene.backdrop?.status || '',
      // Hora, clima, tipo de lugar e movimento (POST /scene, mundo vivo).
      environment: scene.environment || null,
      cast: (scene.cast || []).map((npc) => ({
        id: npc.id,
        title: npc.title,
        portrait: urls[npc.portrait?.id] || '',
        ring: MOOD_RING[npc.mood] || '',
        stance: STANCE_LABEL[npc.stance] || '',
        feeling: feelingText(npc.feeling),
        stepped: reacting && namedIn(said, npc.title),
      })),
    })
  }, [scene, urls, reacting, playerAction, onSceneChange])

  useEffect(() => {
    const ids = []
    if (scene?.backdrop?.image?.id) ids.push(scene.backdrop.image.id)
    for (const npc of scene?.cast || []) {
      if (npc.portrait?.id) ids.push(npc.portrait.id)
    }
    let dead = false
    const created = []
    for (const id of ids) {
      if (urls[id]) continue
      api.fetchImageBlob(id).then((blob) => {
        if (dead) return
        const url = URL.createObjectURL(blob)
        created.push(url)
        urlsRef.current.push(url)
        setUrls((prev) => (prev[id] ? prev : { ...prev, [id]: url }))
      }).catch(() => {})
    }
    return () => {
      dead = true
    }
    // urls de propósito fora das deps: cada id é buscado uma vez.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scene])

  useEffect(() => () => {
    for (const url of urlsRef.current) URL.revokeObjectURL(url)
  }, [])

  if (!scene) return null

  const backdropUrl = urls[scene.backdrop?.image?.id]
  const filters = (scene.atmosphere || '')
    .split('+')
    .map((name) => ATMOSPHERE_FILTER[name])
    .filter(Boolean)
    .join(' ')
  const retry = async () => {
    try {
      setScene(await api.syncScene(adventureId, { retry: true }))
    } catch {
      /* o próximo ciclo do efeito tenta de novo */
    }
  }

  const place = scene.location && scene.location !== 'the current scene'
    ? scene.location
    : ''

  const playingClip = sceneClip.showVideo && sceneClip.clip?.url
  const videoProps = clipVideoDomProps({ reducedMotion: prefersReducedMotion(), autoPlay: true })

  if (!playingClip && !backdropUrl) {
    const failed = scene.backdrop?.status === 'error'
    if (!failed && !scene.notice) return null
    return (
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-subtle/60 px-4 py-1.5 text-[11px] text-warn-200">
        {scene.notice ? <span>{scene.notice}</span> : null}
        {failed && (
          <button type="button" onClick={retry} className="min-h-8 underline decoration-warn-400/60 hover:text-warn-50">
            A pintura da cena falhou. Tentar de novo
          </button>
        )}
      </div>
    )
  }

  return (
    <>
      <section className="play-scene relative overflow-hidden bg-black">
        {backdropUrl && (
          <img src={backdropUrl} alt="" aria-hidden="true" className="play-scene-fill" />
        )}
        {playingClip ? (
          <video
            key={sceneClip.clip.id}
            src={sceneClip.clip.url}
            {...videoProps}
            onError={sceneClip.failPlayback}
            className="play-scene-media"
          />
        ) : (
          <button
            type="button"
            className="absolute inset-0 h-full w-full cursor-zoom-in focus-visible:outline-offset-[-3px]"
            onClick={() => setExpanded(true)}
            aria-label="Ampliar cenário"
          >
            <img
              src={backdropUrl}
              alt={place || 'Cenário da cena'}
              className={`play-scene-media transition-[filter] duration-700 ${filters} ${reacting ? 'scene-react' : ''}`}
            />
            <Maximize2 className="absolute right-2 top-2 h-7 w-7 rounded-md bg-black/65 p-1.5 text-white" aria-hidden="true" />
          </button>
        )}
        {line && !playingClip && (
          <p className="pointer-events-none absolute inset-x-2 bottom-2 truncate rounded-md bg-black/75 px-2 py-1 text-center text-xs text-white">
            {line}
          </p>
        )}
      </section>

      <div className="play-scene-tools flex min-w-0 shrink-0 items-center gap-1.5 overflow-x-auto whitespace-nowrap px-2 py-1.5">
        {scene.backdrop?.status === 'error' && (
          <button
            type="button"
            onClick={retry}
            title="Cenário falhou — repetir"
            className="rounded-full border border-warn-800 bg-canvas/90 px-2.5 py-1 text-[10px] text-warn-200 hover:bg-warn-950/60 transition"
          >
            Repetir cenário
          </button>
        )}
        {sourceImageId && (
          <ClipActions
            className="shrink-0"
            pending={sceneClip.pending}
            hasClip={Boolean(sceneClip.clip?.url)}
            showingVideo={sceneClip.showVideo}
            downloadHref={sceneClip.clip?.url || ''}
            downloadName={mediaDownloadName(sceneClip.clip?.id, sceneClip.clip?.mediaType || 'video/mp4', { prefix: 'clip' })}
            onStart={sceneClip.start}
            onCancel={sceneClip.cancel}
            onShowImage={sceneClip.showImage}
            onShowClip={sceneClip.showClip}
            chipClass="rounded-full border border-subtle bg-canvas/90 px-2.5 py-1 text-[10px] font-medium text-primary hover:bg-elevated transition disabled:opacity-40"
          />
        )}
        {sourceImageId && scene.signature && !playingClip && <SceneArtChip art={sceneArt} />}
        {scene.notice && <span className="text-xs text-warn-200">{scene.notice}</span>}
      </div>
      {sceneArt.open && !playingClip && (
        <div className="play-scene-versions min-w-0 shrink-0 overflow-x-auto">
          <SceneArtStrip art={sceneArt} imagesEnabled={scene.backdrop?.status !== 'disabled'} />
        </div>
      )}
      {expanded && backdropUrl && (
        <Modal title={place || 'Cenário da cena'} wide minimizable={false} onClose={() => setExpanded(false)}>
          <img src={backdropUrl} alt={place || 'Cenário da cena'} className="max-h-[70dvh] w-full rounded-lg object-contain" />
        </Modal>
      )}
    </>
  )
}
