// "Versões" da arte de cena: faixa de miniaturas para escolher outra pintura,
// pedir mais uma ou voltar à anterior. Gerar outra nunca apaga a que estava.
import { useCallback, useEffect, useRef, useState } from 'react'
import { chooseSceneArt, generateSceneArt, getSceneArt, restoreSceneArt } from '../api/media.js'
import { canGenerate, canRestore, chipLabel, finishedPainting, versionItems, versionsSummary } from './sceneArtView.js'
import { useImageUrls } from './useImageUrls.js'

const CHIP = 'rounded-full border border-subtle bg-canvas/90 px-2.5 py-1 text-[10px] font-medium text-primary hover:bg-elevated transition disabled:opacity-40'

export function useSceneArt({ adventureId, signature, onChanged, toast }) {
  const [state, setState] = useState(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const stateRef = useRef(null)
  stateRef.current = state

  const accept = useCallback((next) => {
    const before = stateRef.current
    setState(next)
    if (finishedPainting(before, next) || (before && before.current_id !== next.current_id)) onChanged?.()
  }, [onChanged])

  // Outra cena: a faixa fecha e o estado antigo não vale mais.
  useEffect(() => {
    setState(null)
    setOpen(false)
  }, [adventureId, signature])

  useEffect(() => {
    if (!open || !adventureId || !signature) return undefined
    let dead = false
    let timer = 0
    const load = async () => {
      try {
        const next = await getSceneArt(adventureId, signature)
        if (dead) return
        accept(next)
        if (next.pending) timer = window.setTimeout(load, 4000)
      } catch {
        /* a faixa é acessória: a cena continua */
      }
    }
    load()
    return () => {
      dead = true
      window.clearTimeout(timer)
    }
    // `state?.pending` religa o poll depois de "gerar outra".
  }, [open, adventureId, signature, state?.pending, accept])

  const run = async (call) => {
    setBusy(true)
    try {
      accept(await call())
    } catch (error) {
      toast?.(error.message || 'Não foi possível mudar a arte da cena.')
    } finally {
      setBusy(false)
    }
  }

  return {
    state,
    open,
    busy,
    toggle: () => setOpen((value) => !value),
    generate: () => run(() => generateSceneArt(adventureId, signature)),
    restore: () => run(() => restoreSceneArt(adventureId, signature)),
    choose: (imageId) => run(() => chooseSceneArt(adventureId, signature, imageId)),
  }
}

export function SceneArtChip({ art }) {
  return (
    <button
      type="button"
      onClick={art.toggle}
      aria-expanded={art.open}
      className={CHIP}
      title="Outras versões da arte desta cena"
    >
      {chipLabel(art.state)}
    </button>
  )
}

export function SceneArtStrip({ art, imagesEnabled = true }) {
  const items = versionItems(art.state)
  const urls = useImageUrls(art.open ? items.map((item) => item.id) : [])
  if (!art.open) return null
  return (
    <div
      role="group"
      aria-label="Versões da arte desta cena"
      className="pointer-events-auto flex min-w-0 items-center gap-2 rounded-lg border border-subtle bg-canvas/90 px-2 py-1.5"
    >
      <div className="flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto">
        {items.length === 0 && (
          <span className="text-[10px] text-muted">{art.state ? versionsSummary(art.state) : 'Carregando…'}</span>
        )}
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            disabled={art.busy || item.current}
            aria-pressed={item.current}
            aria-label={item.current ? `${item.label} (atual)` : `Escolher ${item.label.toLowerCase()}`}
            title={item.current ? `${item.label} (atual)` : `Escolher ${item.label.toLowerCase()}`}
            onClick={() => art.choose(item.id)}
            className={`relative h-9 w-16 shrink-0 overflow-hidden rounded border bg-black transition ${
              item.current ? 'border-emerald-500 ring-1 ring-emerald-500' : 'border-subtle hover:border-zinc-400'
            }`}
          >
            {urls[item.id]
              ? <img src={urls[item.id]} alt="" className="h-full w-full object-cover" />
              : <span className="text-[9px] text-muted">…</span>}
            <span className="absolute bottom-0 right-0 rounded-tl bg-canvas/85 px-1 text-[9px] leading-tight text-secondary">
              {item.number}
            </span>
          </button>
        ))}
      </div>
      <div className="flex shrink-0 flex-col items-stretch gap-1 sm:flex-row sm:items-center">
        <button
          type="button"
          onClick={art.generate}
          disabled={art.busy || !canGenerate(art.state, { imagesEnabled })}
          className={CHIP}
        >
          {art.state?.pending ? 'Pintando…' : 'Gerar outra'}
        </button>
        <button
          type="button"
          onClick={art.restore}
          disabled={art.busy || !canRestore(art.state)}
          className={CHIP}
        >
          Voltar à anterior
        </button>
      </div>
      <span className="sr-only" role="status">{art.state ? versionsSummary(art.state) : ''}</span>
    </div>
  )
}
