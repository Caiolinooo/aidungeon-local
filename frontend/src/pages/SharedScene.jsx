import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ChevronLeft, ChevronRight, Download } from 'lucide-react'

import { fetchSharedSceneImage, readSharedScene } from '../api/community.js'
import { getToken } from '../auth.js'
import { cardText, downloadName, imageIds, rangeLabel, sceneLines } from '../components/sharedSceneView.js'

const CARD_W = 1080
const CARD_H = 1350

// Desenha fundo + trecho num canvas e devolve o PNG. Tudo no aparelho.
async function composeCard({ title, lines, backdropUrl }) {
  const canvas = document.createElement('canvas')
  canvas.width = CARD_W
  canvas.height = CARD_H
  const ctx = canvas.getContext('2d')
  ctx.fillStyle = '#111014'
  ctx.fillRect(0, 0, CARD_W, CARD_H)
  if (backdropUrl) {
    const img = await new Promise((resolve) => {
      const el = new Image()
      el.onload = () => resolve(el)
      el.onerror = () => resolve(null)
      el.src = backdropUrl
    })
    if (img) {
      const scale = Math.max(CARD_W / img.width, CARD_H / img.height)
      const w = img.width * scale
      const h = img.height * scale
      ctx.drawImage(img, (CARD_W - w) / 2, (CARD_H - h) / 2, w, h)
    }
  }
  const shade = ctx.createLinearGradient(0, 0, 0, CARD_H)
  shade.addColorStop(0, 'rgba(10,9,12,0.55)')
  shade.addColorStop(0.35, 'rgba(10,9,12,0.72)')
  shade.addColorStop(1, 'rgba(10,9,12,0.94)')
  ctx.fillStyle = shade
  ctx.fillRect(0, 0, CARD_W, CARD_H)

  const pad = 84
  ctx.textBaseline = 'top'
  ctx.fillStyle = '#e2c98a'
  ctx.font = '600 52px Georgia, "Times New Roman", serif'
  const measure = (text) => ctx.measureText(text).width
  let y = pad
  for (const row of cardText([{ kind: 'narration', text: title }], { maxWidth: CARD_W - pad * 2, maxLines: 2, measure })) {
    ctx.fillText(row.text, pad, y)
    y += 64
  }
  y += 28
  ctx.font = '36px Georgia, "Times New Roman", serif'
  const lineHeight = 52
  const maxLines = Math.floor((CARD_H - y - pad - 40) / lineHeight)
  for (const row of cardText(lines, { maxWidth: CARD_W - pad * 2, maxLines, measure })) {
    ctx.fillStyle = row.player ? '#e2c98a' : '#ece8e1'
    if (row.text) ctx.fillText(row.text, pad, y)
    y += row.text ? lineHeight : lineHeight / 2
  }
  ctx.font = '26px system-ui, sans-serif'
  ctx.fillStyle = 'rgba(236,232,225,0.55)'
  ctx.fillText('AI Dungeon Local', pad, CARD_H - pad)
  return new Promise((resolve) => canvas.toBlob(resolve, 'image/png'))
}

// /c/:token — replay somente leitura de um trecho compartilhado. Esta página
// desenha as falas sozinha: não abre a aventura nem a tela de cena do jogo.
export default function SharedScene() {
  const { token = '' } = useParams()
  const [scene, setScene] = useState(null)
  const [error, setError] = useState(null)
  const [images, setImages] = useState({})
  const [index, setIndex] = useState(0)
  const [mode, setMode] = useState('replay')
  const [saving, setSaving] = useState(false)
  const urls = useRef([])

  useEffect(() => {
    let cancel = false
    setScene(null)
    setError(null)
    setIndex(0)
    readSharedScene(token)
      .then((next) => { if (!cancel) setScene(next) })
      .catch((err) => { if (!cancel) setError(err) })
    return () => { cancel = true }
  }, [token])

  useEffect(() => {
    if (!scene) return undefined
    let cancel = false
    for (const id of imageIds(scene.beats)) {
      fetchSharedSceneImage(token, id)
        .then((url) => {
          urls.current.push(url)
          if (!cancel) setImages((map) => ({ ...map, [id]: url }))
        })
        .catch(() => {})
    }
    return () => {
      cancel = true
      urls.current.forEach((url) => URL.revokeObjectURL(url))
      urls.current = []
    }
  }, [scene, token])

  const lines = useMemo(() => sceneLines(scene?.beats), [scene])
  const at = Math.min(index, Math.max(0, lines.length - 1))
  const line = lines[at]
  const step = (delta) => setIndex((value) => Math.min(lines.length - 1, Math.max(0, value + delta)))

  useEffect(() => {
    const onKey = (event) => {
      if (event.key === 'ArrowRight' || event.key === ' ' || event.key === 'Enter') step(1)
      if (event.key === 'ArrowLeft') step(-1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [lines.length]) // eslint-disable-line react-hooks/exhaustive-deps

  const download = async () => {
    setSaving(true)
    try {
      const backdropId = line?.imageId || imageIds(scene.beats)[0]
      const blob = await composeCard({ title: scene.title, lines, backdropUrl: backdropId ? images[backdropId] : '' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = downloadName(scene.title)
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } finally {
      setSaving(false)
    }
  }

  if (error) {
    const needsLogin = error.status === 401
    return (
      <main className="mx-auto flex h-full max-w-sm flex-col justify-center gap-4 px-4 text-center" data-testid="shared-scene-error">
        <h1 className="text-xl font-semibold text-primary">{needsLogin ? 'Trecho só para contas do servidor' : 'Trecho indisponível'}</h1>
        <p className="text-sm text-muted">{error.message}</p>
        <Link to={needsLogin ? '/login' : '/'} className="self-center rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov">
          {needsLogin ? 'Entrar' : 'Ir para o início'}
        </Link>
      </main>
    )
  }
  if (!scene) {
    return <div className="flex h-full items-center justify-center text-sm text-secondary">Abrindo o trecho…</div>
  }

  const backdrop = line?.imageId ? images[line.imageId] : ''
  const btn = 'inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-subtle bg-surface/80 px-3 py-2 text-sm text-primary backdrop-blur hover:bg-elevated disabled:opacity-40'
  return (
    <div className="relative flex h-full flex-col bg-canvas text-primary" data-testid="shared-scene">
      {backdrop && mode === 'replay' && (
        <img src={backdrop} alt="" className="absolute inset-0 h-full w-full object-cover" />
      )}
      <div className="absolute inset-0 bg-gradient-to-b from-canvas/70 via-canvas/40 to-canvas/95" aria-hidden="true" />

      <header className="relative z-10 flex flex-wrap items-center gap-2 px-4 py-3">
        <div className="min-w-0 basis-full sm:flex-1 sm:basis-0">
          <h1 className="truncate font-prose text-lg font-semibold sm:text-2xl">{scene.title}</h1>
          <p className="truncate text-xs text-secondary">
            {scene.adventure_title !== scene.title ? `${scene.adventure_title} · ` : ''}
            {rangeLabel(scene.from_seq, scene.to_seq)}
            {scene.shared_by ? ` · compartilhado por ${scene.shared_by}` : ''}
          </p>
        </div>
        <button type="button" onClick={() => setMode(mode === 'replay' ? 'texto' : 'replay')} className={btn}>
          {mode === 'replay' ? 'Ler tudo' : 'Replay'}
        </button>
        <button type="button" data-testid="shared-scene-download" disabled={saving} onClick={download} className={btn}>
          <Download className="h-4 w-4" aria-hidden="true" />
          {saving ? 'Montando…' : 'Baixar como imagem'}
        </button>
      </header>

      {mode === 'texto' ? (
        <main className="relative z-10 mx-auto w-full max-w-3xl flex-1 overflow-y-auto px-4 pb-10">
          {scene.beats.map((beat) => (
            <article key={beat.seq} className="mb-5">
              {beat.image_id && images[beat.image_id] && (
                <img src={images[beat.image_id]} alt="Cena deste turno" className="mb-3 w-full rounded-xl border border-subtle" />
              )}
              <div className={`mb-1 text-xs font-semibold uppercase tracking-wide ${beat.kind === 'player' ? 'text-accent-pri' : 'text-muted'}`}>
                {beat.speaker}
              </div>
              <p className={`whitespace-pre-wrap font-prose text-base leading-relaxed ${beat.kind === 'player' ? 'text-accent-pri' : 'text-primary'}`}>
                {beat.text}
              </p>
            </article>
          ))}
        </main>
      ) : (
        <main className="relative z-10 flex flex-1 flex-col justify-end px-3 pb-[max(1rem,env(safe-area-inset-bottom))] sm:px-6">
          <div
            role="button"
            tabIndex={0}
            aria-label="Avançar"
            onClick={() => step(1)}
            onKeyDown={(event) => { if (event.key === 'Enter') { event.stopPropagation(); step(1) } }}
            className="mx-auto w-full max-w-3xl cursor-pointer rounded-2xl border border-subtle bg-surface/90 p-4 shadow-2xl backdrop-blur sm:p-6"
          >
            <div className={`mb-2 text-xs font-semibold uppercase tracking-wide ${line?.kind === 'player' ? 'text-accent-pri' : 'text-muted'}`}>
              {line?.speaker}
            </div>
            <p aria-live="polite" className="min-h-[5.5rem] whitespace-pre-wrap font-prose text-base leading-relaxed sm:text-lg">
              {line?.text}
            </p>
          </div>
          <div className="mx-auto mt-3 flex w-full max-w-3xl items-center justify-between gap-2">
            <button type="button" aria-label="Voltar" disabled={at === 0} onClick={() => step(-1)} className={btn}>
              <ChevronLeft className="h-4 w-4" aria-hidden="true" /> Voltar
            </button>
            <span className="text-xs text-secondary" data-testid="shared-scene-position">{lines.length ? `${at + 1} / ${lines.length}` : '0 / 0'}</span>
            <button type="button" aria-label="Avançar" disabled={at >= lines.length - 1} onClick={() => step(1)} className={btn}>
              Avançar <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </main>
      )}
      {!getToken() && (
        <p className="relative z-10 pb-2 text-center text-[11px] text-muted">Trecho público compartilhado de uma aventura.</p>
      )}
    </div>
  )
}
