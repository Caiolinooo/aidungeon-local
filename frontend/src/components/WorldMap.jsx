import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { api } from '../api.js'
import { getWorldMap, travelByLink, travelTo } from '../api/worldMap.js'
import { useToast } from './Toast.jsx'
import LocationArtChoice from './LocationArtChoice.jsx'
import { setArea } from '../api/character.js'
import {
  boundsOf, centerOn, fitView, hueOf, levelLabel, neighborInDirection, placed, pointOf,
  reachableFrom, realmRows, realmSummary, regionBorders, regionLabel, roadsOf, spacingOf,
  terrainCells, travelPointsFrom, zoomView,
} from './worldMapView.js'

// Paleta do território: pergaminho próprio, legível no tema claro e no escuro.
const INK = '#4a3b2a'
const PAPER = '#ece2c8'
const FOG = '#2b261f'

// Imagens dos locais já geradas no mundo: viram miniatura no marcador e foto na inspeção.
function useLocationImages(locations) {
  const [urls, setUrls] = useState({})
  const urlsRef = useRef({})
  const wanted = useMemo(
    () => (locations || []).filter((loc) => loc.image?.id).slice(0, 40).map((loc) => [loc.id, loc.image.id]),
    [locations],
  )
  useEffect(() => {
    let alive = true
    ;(async () => {
      for (const [cardId, imageId] of wanted) {
        const known = urlsRef.current[cardId]
        if (known?.imageId === imageId) continue
        try {
          const blob = await api.fetchImageBlob(imageId)
          if (!alive) return
          if (known) URL.revokeObjectURL(known.url)
          urlsRef.current = { ...urlsRef.current, [cardId]: { imageId, url: URL.createObjectURL(blob) } }
          setUrls(urlsRef.current)
        } catch {
          // Sem imagem: o marcador fica com o desenho padrão.
        }
      }
    })()
    return () => { alive = false }
  }, [wanted])
  useEffect(() => () => {
    for (const item of Object.values(urlsRef.current)) URL.revokeObjectURL(item.url)
  }, [])
  return urls
}

function useSize(ref) {
  const [size, setSize] = useState({ w: 0, h: 0 })
  useEffect(() => {
    const node = ref.current
    if (!node) return undefined
    const update = () => setSize({ w: node.clientWidth, h: node.clientHeight })
    update()
    if (typeof ResizeObserver === 'undefined') return undefined
    const observer = new ResizeObserver(update)
    observer.observe(node)
    return () => observer.disconnect()
  }, [ref])
  return size
}

function TerrainGlyph({ cell }) {
  const s = cell.size
  const { x, y } = cell
  switch (cell.kind) {
    case 'water':
      return (
        <g>
          <ellipse cx={x} cy={y} rx={s * 0.62} ry={s * 0.46} fill="#9fbfc4" opacity="0.75" />
          <path d={`M${x - s * 0.3} ${y} q${s * 0.08} ${-s * 0.08} ${s * 0.16} 0 t${s * 0.16} 0 t${s * 0.16} 0`} fill="none" stroke="#5f8c94" strokeWidth={s * 0.035} />
        </g>
      )
    case 'forest':
      return (
        <g fill="#6d8a55" stroke="#4d6a3a" strokeWidth={s * 0.02}>
          <path d={`M${x - s * 0.22} ${y + s * 0.12} l${s * 0.12} ${-s * 0.3} l${s * 0.12} ${s * 0.3}z`} />
          <path d={`M${x + s * 0.02} ${y + s * 0.2} l${s * 0.13} ${-s * 0.34} l${s * 0.13} ${s * 0.34}z`} />
          <path d={`M${x - s * 0.08} ${y - s * 0.02} l${s * 0.1} ${-s * 0.26} l${s * 0.1} ${s * 0.26}z`} />
        </g>
      )
    case 'hills':
      return (
        <path d={`M${x - s * 0.3} ${y + s * 0.08} q${s * 0.15} ${-s * 0.24} ${s * 0.3} 0 q${s * 0.15} ${-s * 0.2} ${s * 0.3} 0`} fill="none" stroke="#8a7350" strokeWidth={s * 0.04} strokeLinecap="round" />
      )
    case 'mountain':
      return (
        <g>
          <path d={`M${x - s * 0.34} ${y + s * 0.2} L${x} ${y - s * 0.32} L${x + s * 0.34} ${y + s * 0.2}z`} fill="#a8998a" stroke="#5c4f40" strokeWidth={s * 0.03} strokeLinejoin="round" />
          <path d={`M${x - s * 0.1} ${y - s * 0.16} L${x} ${y - s * 0.32} L${x + s * 0.1} ${y - s * 0.16} L${x + s * 0.03} ${y - s * 0.12} L${x - s * 0.03} ${y - s * 0.15}z`} fill="#f6f1e6" />
        </g>
      )
    default:
      return cell.e > 0.42
        ? <path d={`M${x - s * 0.08} ${y} l${s * 0.03} ${-s * 0.08} M${x + s * 0.02} ${y} l${s * 0.03} ${-s * 0.09}`} stroke="#a59a72" strokeWidth={s * 0.025} />
        : null
  }
}

function Territory({ locations, seed, currentId, selectedId, reachable, images, onSelect, focusKey }) {
  const uid = useId().replace(/:/g, '')
  const boxRef = useRef(null)
  const size = useSize(boxRef)
  const [view, setView] = useState(null)
  const [focusedId, setFocusedId] = useState(null)
  const markerRefs = useRef({})
  const drag = useRef({ pointers: new Map(), moved: false, start: null })
  const spots = useMemo(() => placed(locations), [locations])
  const spacing = useMemo(() => spacingOf(locations), [locations])
  const layoutKey = spots.map((loc) => loc.id).join(',')
  const aspect = size.w && size.h ? size.w / size.h : 1

  const fitAll = useCallback(() => {
    setView(fitView(boundsOf(spots), aspect))
  }, [spots, aspect])

  // Ajusta a câmera quando o conjunto visível muda ou a tela muda de proporção.
  useEffect(() => {
    if (size.w && size.h) fitAll()
  }, [layoutKey, size.w, size.h]) // eslint-disable-line react-hooks/exhaustive-deps

  // Depois de viajar, a câmera vai ao novo local atual.
  useEffect(() => {
    if (!focusKey) return
    const target = spots.find((loc) => loc.id === focusKey.id)
    if (target) setView((v) => (v ? centerOn(v, pointOf(target)) : v))
  }, [focusKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const toWorld = useCallback((clientX, clientY) => {
    const rect = boxRef.current.getBoundingClientRect()
    return {
      x: view.x + ((clientX - rect.left) / rect.width) * view.w,
      y: view.y + ((clientY - rect.top) / rect.height) * view.h,
    }
  }, [view])

  useEffect(() => {
    const node = boxRef.current
    if (!node || !view) return undefined
    const onWheel = (event) => {
      event.preventDefault()
      const anchor = toWorld(event.clientX, event.clientY)
      setView((v) => zoomView(v, event.deltaY > 0 ? 1.15 : 1 / 1.15, anchor))
    }
    node.addEventListener('wheel', onWheel, { passive: false })
    return () => node.removeEventListener('wheel', onWheel)
  }, [view, toWorld])

  const onPointerDown = (event) => {
    drag.current.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY })
    drag.current.moved = false
    drag.current.start = { x: event.clientX, y: event.clientY }
  }
  const onPointerMove = (event) => {
    const pointers = drag.current.pointers
    const prev = pointers.get(event.pointerId)
    if (!prev || !view || !size.w) return
    const next = { x: event.clientX, y: event.clientY }
    if (pointers.size === 1) {
      const dx = next.x - prev.x
      const dy = next.y - prev.y
      if (Math.hypot(next.x - drag.current.start.x, next.y - drag.current.start.y) > 5) drag.current.moved = true
      setView((v) => ({ ...v, x: v.x - (dx / size.w) * v.w, y: v.y - (dy / size.h) * v.h }))
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.entries()].map(([id, p]) => (id === event.pointerId ? next : p))
      const [pa, pb] = [...pointers.values()]
      const before = Math.hypot(pa.x - pb.x, pa.y - pb.y)
      const after = Math.hypot(a.x - b.x, a.y - b.y)
      drag.current.moved = true
      if (before > 0 && after > 0) {
        const anchor = toWorld((a.x + b.x) / 2, (a.y + b.y) / 2)
        setView((v) => zoomView(v, before / after, anchor))
      }
    }
    pointers.set(event.pointerId, next)
  }
  const onPointerUp = (event) => {
    drag.current.pointers.delete(event.pointerId)
  }

  const pick = (id) => {
    if (drag.current.moved) return
    onSelect(id)
  }

  const onMarkerKey = (event, id) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      onSelect(id)
      return
    }
    if (event.key.startsWith('Arrow')) {
      event.preventDefault()
      const next = neighborInDirection(spots, id, event.key)
      if (next) {
        markerRefs.current[next]?.focus()
        onSelect(next)
      }
    }
  }

  const onMapKey = (event) => {
    if (event.key === '+' || event.key === '=') setView((v) => zoomView(v, 1 / 1.25))
    else if (event.key === '-' || event.key === '_') setView((v) => zoomView(v, 1.25))
    else if (event.key === '0') fitAll()
  }

  const unit = view && size.w ? view.w / size.w : 1
  const cells = useMemo(
    () => (view ? terrainCells(seed || 1, view, spacing) : []),
    [seed, view, spacing],
  )
  const borders = useMemo(() => regionBorders(spots), [spots])
  const roads = useMemo(() => roadsOf(spots), [spots])
  const current = spots.find((loc) => loc.id === currentId)
  const clear = spacing * 0.3
  const visibleCells = cells.filter((cell) => cell.kind === 'plain' || cell.kind === 'hills' || !spots.some((loc) => {
    const p = pointOf(loc)
    return Math.hypot(p.x - cell.x, p.y - cell.y) < clear + cell.size * 0.4
  }))
  const r = 11 * unit
  const big = (v) => (view ? { x: view.x - view.w, y: view.y - view.h, w: view.w * 3, h: view.h * 3 } : v)
  const outer = big(null)

  return (
    <div ref={boxRef} className="relative h-full w-full touch-none select-none overflow-hidden" style={{ background: PAPER }}>
      {view && size.w > 0 && (
        <svg
          role="application"
          aria-label="Território do mundo. Setas mudam de local, mais e menos aproximam, zero mostra tudo."
          aria-roledescription="mapa"
          viewBox={`${view.x} ${view.y} ${view.w} ${view.h}`}
          preserveAspectRatio="xMidYMid meet"
          className="h-full w-full cursor-grab active:cursor-grabbing"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onPointerLeave={onPointerUp}
          onKeyDown={onMapKey}
        >
          <defs>
            <filter id={`blur-${uid}`} x="-50%" y="-50%" width="200%" height="200%">
              <feGaussianBlur stdDeviation={spacing * 0.35} />
            </filter>
            <mask id={`fog-${uid}`} maskUnits="userSpaceOnUse" x={outer.x} y={outer.y} width={outer.w} height={outer.h}>
              <rect x={outer.x} y={outer.y} width={outer.w} height={outer.h} fill="white" />
              <g filter={`url(#blur-${uid})`}>
                {spots.map((loc) => {
                  const p = pointOf(loc)
                  return <circle key={loc.id} cx={p.x} cy={p.y} r={spacing * (loc.id === currentId ? 1.6 : 1.25)} fill="black" />
                })}
                {roads.map((road) => (
                  <line key={road.key} x1={road.from.x} y1={road.from.y} x2={road.to.x} y2={road.to.y} stroke="black" strokeWidth={spacing * 0.9} strokeLinecap="round" />
                ))}
              </g>
            </mask>
            {spots.filter((loc) => images[loc.id]).map((loc) => {
              const p = pointOf(loc)
              return (
                <clipPath key={loc.id} id={`clip-${uid}-${loc.id}`}>
                  <circle cx={p.x} cy={p.y} r={r * 1.15} />
                </clipPath>
              )
            })}
          </defs>

          <rect x={outer.x} y={outer.y} width={outer.w} height={outer.h} fill={PAPER} />
          <g aria-hidden="true">
            {visibleCells.map((cell) => <TerrainGlyph key={cell.key} cell={cell} />)}
          </g>

          <g aria-hidden="true">
            {borders.map((border) => (
              <g key={border.label}>
                <path
                  d={`M${border.hull.map((p) => `${p.x} ${p.y}`).join(' L')} Z`}
                  fill={`hsla(${border.hue}, 45%, 48%, 0.1)`}
                  stroke={`hsla(${border.hue}, 40%, 32%, 0.7)`}
                  strokeWidth={1.6 * unit}
                  strokeDasharray={`${7 * unit} ${4 * unit}`}
                  strokeLinejoin="round"
                />
                <text x={border.labelAt.x} y={border.labelAt.y} textAnchor="middle" fontSize={11 * unit} fill={`hsl(${border.hue}, 35%, 26%)`} style={{ letterSpacing: `${1.5 * unit}px`, textTransform: 'uppercase', fontWeight: 600 }}>
                  {border.label}
                </text>
              </g>
            ))}
          </g>

          <g aria-hidden="true">
            {roads.map((road) => {
              const other = road.fromId === currentId ? road.toId : road.toId === currentId ? road.fromId : null
              const live = Boolean(other && reachable?.[other])
              return (
                <line
                  key={road.key}
                  x1={road.from.x} y1={road.from.y} x2={road.to.x} y2={road.to.y}
                  stroke={live ? '#b0442c' : '#7a5b3a'}
                  strokeWidth={(live ? 3 : 2.2) * unit}
                  strokeDasharray={`${6 * unit} ${4 * unit}`}
                  strokeLinecap="round"
                />
              )
            })}
          </g>

          <rect x={outer.x} y={outer.y} width={outer.w} height={outer.h} fill={FOG} opacity="0.82" mask={`url(#fog-${uid})`} aria-hidden="true" />

          {spots.map((loc) => {
            const p = pointOf(loc)
            const isCurrent = loc.id === currentId
            const isSelected = loc.id === selectedId
            const link = reachable?.[loc.id]
            const hiddenExits = (loc.links || []).filter((item) => item.hidden).length
            const status = [
              isCurrent && 'local atual',
              link && `destino alcançável${link.distance_km != null ? `, ${link.distance_km} km` : ''}`,
              loc.locked && 'reino desconhecido',
              loc.travel_point && 'ponto de viagem',
              levelLabel(loc) && levelLabel(loc).replace('Nv', 'nível'),
              hiddenExits && `${hiddenExits} saída${hiddenExits > 1 ? 's' : ''} não revelada${hiddenExits > 1 ? 's' : ''}`,
            ].filter(Boolean).join(', ')
            const img = images[loc.id]
            return (
              <g
                key={loc.id}
                ref={(node) => { markerRefs.current[loc.id] = node }}
                role="button"
                tabIndex={0}
                aria-label={`${loc.title}${status ? `, ${status}` : ''}`}
                aria-pressed={isSelected}
                onClick={() => pick(loc.id)}
                onKeyDown={(event) => onMarkerKey(event, loc.id)}
                onFocus={() => setFocusedId(loc.id)}
                onBlur={() => setFocusedId((id) => (id === loc.id ? null : id))}
                className="cursor-pointer outline-none"
              >
                {focusedId === loc.id && (
                  <circle cx={p.x} cy={p.y} r={r * 2.05} fill="none" stroke="#1f6feb" strokeWidth={2.5 * unit} strokeDasharray={`${4 * unit} ${2.5 * unit}`} />
                )}
                <circle cx={p.x} cy={p.y} r={r * 2.2} fill="transparent" />
                {isCurrent && (
                  <circle cx={p.x} cy={p.y} r={r * 1.9} fill="none" stroke="#b0442c" strokeWidth={2 * unit} opacity="0.7">
                    <animate attributeName="r" values={`${r * 1.5};${r * 2.2};${r * 1.5}`} dur="2.4s" repeatCount="indefinite" />
                  </circle>
                )}
                <circle
                  cx={p.x} cy={p.y} r={r * 1.35}
                  fill={isCurrent ? '#b0442c' : link ? '#f4ead2' : '#d9ccae'}
                  stroke={isSelected ? '#1f6feb' : link ? '#b0442c' : INK}
                  strokeWidth={(isSelected ? 3 : 1.8) * unit}
                  strokeDasharray={loc.locked ? `${3 * unit} ${2 * unit}` : undefined}
                />
                {img ? (
                  <image href={img.url} x={p.x - r * 1.15} y={p.y - r * 1.15} width={r * 2.3} height={r * 2.3} preserveAspectRatio="xMidYMid slice" clipPath={`url(#clip-${uid}-${loc.id})`} />
                ) : (
                  <path d={`M${p.x - r * 0.55} ${p.y + r * 0.45} L${p.x} ${p.y - r * 0.6} L${p.x + r * 0.55} ${p.y + r * 0.45}Z`} fill={isCurrent ? '#f4ead2' : INK} />
                )}
                {loc.travel_point && (
                  <g aria-hidden="true">
                    <path d={`M${p.x - r * 1.2} ${p.y - r * 1.85} l${r * 0.5} ${r * 0.5} l${-r * 0.5} ${r * 0.5} l${-r * 0.5} ${-r * 0.5}z`} fill="#1f6feb" stroke="#f4ead2" strokeWidth={unit} />
                  </g>
                )}
                {hiddenExits > 0 && (
                  <g aria-hidden="true">
                    <circle cx={p.x + r * 1.2} cy={p.y - r * 1.2} r={r * 0.62} fill={FOG} stroke="#f4ead2" strokeWidth={unit} />
                    <text x={p.x + r * 1.2} y={p.y - r * 0.98} textAnchor="middle" fontSize={r * 0.8} fill="#f4ead2" fontWeight="700">?</text>
                  </g>
                )}
                <text
                  x={p.x} y={p.y + r * 2.6} textAnchor="middle" fontSize={12.5 * unit} fontWeight={isCurrent || isSelected ? 700 : 600}
                  fill={INK} stroke={PAPER} strokeWidth={3.2 * unit} paintOrder="stroke" style={{ pointerEvents: 'none' }}
                >
                  {loc.title.length > 26 ? `${loc.title.slice(0, 25)}…` : loc.title}
                </text>
              </g>
            )
          })}
        </svg>
      )}
      <div className="absolute right-2 top-2 flex flex-col gap-1">
        <button type="button" aria-label="Aproximar" onClick={() => setView((v) => v && zoomView(v, 1 / 1.3))} className="flex h-10 w-10 items-center justify-center rounded-md border border-[#7a5b3a] bg-[#f4ead2]/95 text-lg text-[#4a3b2a] shadow">+</button>
        <button type="button" aria-label="Afastar" onClick={() => setView((v) => v && zoomView(v, 1.3))} className="flex h-10 w-10 items-center justify-center rounded-md border border-[#7a5b3a] bg-[#f4ead2]/95 text-lg text-[#4a3b2a] shadow">−</button>
        <button type="button" aria-label="Centralizar no local atual" disabled={!current} onClick={() => current && setView((v) => v && centerOn(v, pointOf(current)))} className="flex h-10 w-10 items-center justify-center rounded-md border border-[#7a5b3a] bg-[#f4ead2]/95 text-base text-[#4a3b2a] shadow disabled:opacity-40">◎</button>
        <button type="button" aria-label="Mostrar todo o território conhecido" onClick={fitAll} className="flex h-10 w-10 items-center justify-center rounded-md border border-[#7a5b3a] bg-[#f4ead2]/95 text-base text-[#4a3b2a] shadow">⤢</button>
      </div>
      <div aria-hidden="true" className="pointer-events-none absolute bottom-2 left-2 hidden flex-wrap gap-x-3 gap-y-1 rounded-md bg-[#f4ead2]/90 px-2 py-1 text-[10px] text-[#4a3b2a] shadow sm:flex">
        <span><span className="inline-block h-2 w-2 rounded-full bg-[#b0442c]" /> você</span>
        <span><span className="inline-block h-2 w-2 rounded-full border border-[#b0442c] bg-[#f4ead2]" /> alcançável</span>
        <span>? saída na névoa</span>
        <span><span className="inline-block h-2 w-2 rotate-45 bg-[#1f6feb]" /> ponto de viagem</span>
      </div>
    </div>
  )
}

function Areas({ location, area, onArea, busy }) {
  const rows = location.areas || []
  if (!location.current || !rows.length) return null
  return (
    <div className="mt-2 flex flex-wrap items-center gap-1">
      <span className="text-[11px] text-muted">Áreas:</span>
      {rows.map((row) => (
        <button
          key={row.name}
          type="button"
          title={row.description || ''}
          onClick={() => onArea(area === row.name ? '' : row.name)}
          disabled={busy}
          className={`rounded-full border px-2 py-0.5 text-[11px] disabled:opacity-40 ${area === row.name ? 'border-accent-pri bg-accent-pri/20 text-accent-pri' : 'border-subtle text-secondary hover:bg-elevated'}`}
        >
          {row.name}
        </button>
      ))}
    </div>
  )
}

function statusOf(location, reachable, pointIds) {
  if (location.current) return 'Local atual'
  const link = reachable[location.id]
  if (location.locked) return 'Reino desconhecido'
  if (link) return `Destino alcançável${link.distance_km != null ? ` · ${link.distance_km} km` : ''}`
  if (pointIds?.has(location.id)) return 'Alcançável por ponto de viagem'
  return 'Sem rota conhecida daqui'
}

// Inspeção grátis: só lê o que o mapa já carregou. Viajar é botão explícito.
function Inspector({ location, byId, reachable, points, image, busy, area, onArea, onTravel, onTravelLink, onImage, onSelect, onClose, adventureId, canSetArt, onArtChanged }) {
  const link = reachable[location.id]
  const pointIds = new Set(points.map((row) => row.id))
  const byPoint = !link && pointIds.has(location.id)
  const level = levelLabel(location)
  const known = (location.links || []).filter((item) => !item.hidden && byId[item.to_card_id])
  const hidden = (location.links || []).filter((item) => item.hidden)
  return (
    <section aria-label={`Inspeção: ${location.title}`} className="flex max-h-full min-h-0 flex-col overflow-y-auto p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-base font-semibold text-primary">{location.title}</h3>
          <p className="text-[11px] uppercase tracking-wide text-muted">
            {regionLabel(location) || 'Sem região'}
            {level && <span title="Faixa de nível da região" className="ml-2 rounded-full border border-subtle px-1.5 py-0.5 normal-case tracking-normal text-secondary">{level}</span>}
          </p>
        </div>
        <button type="button" onClick={onClose} aria-label="Fechar inspeção" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-elevated">✕</button>
      </div>
      <p className={`mt-1 text-xs font-medium ${location.current ? 'text-accent-pri' : link ? 'text-primary' : 'text-muted'}`}>
        {statusOf(location, reachable, pointIds)}{location.current && area ? ` · ${area}` : ''}
        {location.travel_point ? ' · Ponto de viagem' : ''}
      </p>
      {image ? (
        <img src={image.url} alt={location.title} className="mt-2 max-h-40 w-full rounded-lg bg-black object-cover" />
      ) : null}
      {location.entry && <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-secondary">{location.entry}</p>}
      <Areas location={location} area={area} onArea={onArea} busy={busy} />
      <div className="mt-3 flex flex-wrap gap-2">
        {link && !location.locked && (
          <button type="button" onClick={() => onTravel(location.id)} disabled={busy} className="rounded-md bg-accent-pri px-3 py-2 text-xs font-semibold text-canvas disabled:opacity-40">
            Viajar para cá
          </button>
        )}
        {byPoint && (
          <button type="button" onClick={() => onTravel(location.id)} disabled={busy} className="rounded-md bg-accent-pri px-3 py-2 text-xs font-semibold text-canvas disabled:opacity-40">
            Usar ponto de viagem
          </button>
        )}
        <button type="button" onClick={() => onImage(location)} disabled={busy} className="rounded-md border border-subtle px-3 py-2 text-xs text-secondary hover:bg-elevated disabled:opacity-40">
          {image ? 'Nova imagem' : 'Gerar imagem'}
        </button>
        {canSetArt && (
          <LocationArtChoice adventureId={adventureId} location={location} busy={busy} onDone={onArtChanged} />
        )}
      </div>
      {location.current && location.travel_point && (
        <div className="mt-3">
          <h4 className="text-[11px] uppercase tracking-wide text-muted">Usar ponto de viagem</h4>
          {points.length ? (
            <ul className="mt-1 flex flex-col gap-1">
              {points.map((row) => (
                <li key={row.id} className="flex items-center justify-between gap-2 rounded-md border border-subtle px-2 py-1.5 text-xs text-secondary">
                  <button type="button" onClick={() => onSelect(row.id)} className="min-w-0 flex-1 truncate text-left hover:text-primary">
                    ◆ {row.title}{levelLabel(row) ? <span className="text-muted"> · {levelLabel(row)}</span> : null}
                  </button>
                  <button type="button" onClick={() => onTravel(row.id)} disabled={busy} aria-label={`Usar ponto de viagem até ${row.title}`} className="shrink-0 rounded-md border border-accent-800 px-2 py-1 text-[11px] text-accent-pri disabled:opacity-40">
                    Ir
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-xs text-muted">Nenhum outro ponto de viagem descoberto ainda.</p>
          )}
        </div>
      )}
      {(known.length > 0 || hidden.length > 0) && (
        <div className="mt-3">
          <h4 className="text-[11px] uppercase tracking-wide text-muted">Saídas</h4>
          <ul className="mt-1 flex flex-col gap-1">
            {known.map((item) => (
              <li key={`${item.id}-${item.to_card_id}`}>
                <button type="button" onClick={() => onSelect(item.to_card_id)} className="w-full rounded-md border border-subtle px-2 py-1.5 text-left text-xs text-secondary hover:bg-elevated">
                  → {item.to_title}{item.distance_km != null ? <span className="text-muted"> · {item.distance_km} km</span> : null}
                </button>
              </li>
            ))}
            {hidden.map((item) => (
              <li key={item.id} className="flex items-center justify-between gap-2 rounded-md border border-dashed border-subtle px-2 py-1.5 text-xs text-muted">
                <span>Saída não revelada</span>
                {location.current && (
                  <button type="button" onClick={() => onTravelLink(item.id)} disabled={busy} className="rounded-md border border-accent-800 px-2 py-1 text-[11px] text-accent-pri disabled:opacity-40">
                    Seguir
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

// Alternativa em lista ao território: mesma informação, só botões e teclado.
function PlaceList({ locations, reachable, points, selectedId, onSelect, onTravel, busy }) {
  const pointIds = new Set(points.map((row) => row.id))
  const groups = new Map()
  for (const loc of locations) {
    const label = regionLabel(loc) || 'Sem região'
    if (!groups.has(label)) groups.set(label, [])
    groups.get(label).push(loc)
  }
  return (
    <div className="flex flex-col gap-4">
      {[...groups.entries()].map(([label, rows]) => (
        <section key={label} aria-label={label}>
          <h2 className="flex items-center gap-2 text-[11px] uppercase tracking-wide text-muted">
            <span className="inline-block h-2 w-2 rounded-full" style={{ background: `hsl(${hueOf(label)}, 45%, 45%)` }} />
            {label}
          </h2>
          <ul className="mt-1 flex flex-col gap-1">
            {rows.map((loc) => (
              <li key={loc.id} className={`flex items-center gap-2 rounded-lg border p-2 ${loc.current ? 'border-accent-pri bg-accent-pri/10' : selectedId === loc.id ? 'border-accent-800' : 'border-subtle bg-surface'}`}>
                <button type="button" onClick={() => onSelect(loc.id)} className="min-w-0 flex-1 text-left">
                  <span className="block truncate text-sm font-medium text-primary">{loc.title}</span>
                  <span className="block text-[11px] text-muted">
                    {statusOf(loc, reachable, pointIds)}{levelLabel(loc) ? ` · ${levelLabel(loc)}` : ''}
                  </span>
                </button>
                {(reachable[loc.id] || pointIds.has(loc.id)) && !loc.locked && (
                  <button type="button" onClick={() => onTravel(loc.id)} disabled={busy} aria-label={`Viajar para ${loc.title}`} className="shrink-0 rounded-md border border-accent-800 px-2 py-1 text-xs text-accent-pri disabled:opacity-40">
                    Viajar
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

// Reinos do mundo: quais já estão abertos ao grupo e quais seguem fechados.
function RealmPanel({ realms }) {
  const rows = realmRows(realms)
  if (!rows.length) return null
  return (
    <details className="group mt-2 text-xs">
      <summary className="flex min-h-8 cursor-pointer list-none items-center gap-2 text-secondary hover:text-primary">
        <span className="rounded-full border border-subtle px-2 py-0.5">Reinos</span>
        <span className="text-muted">{realmSummary(realms)}</span>
        <span aria-hidden="true" className="text-muted transition-transform group-open:rotate-90">›</span>
      </summary>
      <ul className="mt-1 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map((row) => (
          <li key={row.name} className={`rounded-md border px-2 py-1.5 ${row.known ? 'border-subtle bg-surface' : 'border-dashed border-subtle text-muted'}`}>
            <span className={`font-medium ${row.known ? 'text-primary' : ''}`}>
              <span aria-hidden="true">{row.known ? '🔓' : '🔒'}</span> {row.name}
            </span>
            <span className="ml-1 text-[11px] text-muted">{row.known ? 'aberto' : 'fechado'}</span>
            {row.description && <p className="mt-0.5 text-[11px] leading-snug text-secondary">{row.description}</p>}
          </li>
        ))}
      </ul>
    </details>
  )
}

function JournalList({ entries }) {
  if (!entries.length) {
    return <p className="text-xs text-muted">Nenhum evento registrado ainda.</p>
  }
  return (
    <ol className="space-y-2">
      {entries.map((entry) => (
        <li key={entry.id} className="rounded-lg border border-subtle bg-elevated/40 p-2">
          <div className="flex items-center justify-between gap-2">
            <strong className="text-xs text-primary">{entry.title}</strong>
            <span className="text-[10px] uppercase tracking-wide text-muted">{({ travel: 'viagem', discovery: 'descoberta' })[entry.kind] || entry.kind}</span>
          </div>
          <p className="mt-1 text-xs text-secondary">{entry.text}</p>
          {entry.related?.length > 0 && (
            <div className="mt-1 flex flex-wrap gap-1">
              {entry.related.map((item, index) => (
                <span key={index} className="rounded-full bg-surface px-2 py-0.5 text-[10px] text-muted">
                  {item.title || item.type}
                </span>
              ))}
            </div>
          )}
        </li>
      ))}
    </ol>
  )
}

// `onTravel({ cardId } | { linkId })`: a tela de jogo faz da viagem um turno
// (ação "Viajo para X" + narração da chegada) e fecha o mapa. Sem ela, o mapa
// só move o grupo, sem narrar (uso avulso).
export default function WorldMap({ adventure, open = true, onClose, onTravelled, onTravel }) {
  const toast = useToast()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState('map')
  const [selectedId, setSelectedId] = useState(null)
  const [focusKey, setFocusKey] = useState(null)
  const [showGenerate, setShowGenerate] = useState(false)
  const [name, setName] = useState('')
  const [reference, setReference] = useState('')
  const [webSearch, setWebSearch] = useState(true)
  const [worldType, setWorldType] = useState('real')
  const [canSetArt, setCanSetArt] = useState(false)
  const shellRef = useRef(null)
  const shell = useSize(shellRef)

  const load = useCallback(async () => {
    if (!adventure?.id) return null
    setLoading(true)
    try {
      const next = await getWorldMap(adventure.id)
      setData(next)
      // Só o dono escolhe a ilustração; as outras respostas do mapa não trazem isto.
      setCanSetArt(Boolean(next?.can_set_art))
      return next
    } catch (e) {
      toast(e.message)
      return null
    } finally {
      setLoading(false)
    }
  }, [adventure?.id, toast]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (open) load() }, [open, load])
  useEffect(() => {
    if (data?.world_type) setWorldType(data.world_type)
  }, [data?.world_type])

  const locations = data?.locations || []
  const entries = data?.journal || []
  const byId = useMemo(() => Object.fromEntries(locations.map((loc) => [loc.id, loc])), [locations])
  const current = locations.find((loc) => loc.current) || null
  const reachable = useMemo(() => reachableFrom(current), [current])
  const points = useMemo(() => travelPointsFrom(current, locations, reachable), [current, locations, reachable])
  const images = useLocationImages(locations)
  const selected = selectedId ? byId[selectedId] : null

  const changeWorldType = async (value) => {
    setWorldType(value)
    try {
      await api.setWorldType(adventure.id, value)
      await load()
    } catch (e) {
      toast(e.message)
    }
  }

  const afterTravel = async (result) => {
    const notes = result?.trip?.notes || []
    toast([`Você chegou a ${result?.location?.title || 'um novo local'}.`, ...notes].join(' '), 'ok')
    await load()
    if (result?.location?.id) {
      setSelectedId(result.location.id)
      setFocusKey({ id: result.location.id })
    }
    onTravelled?.(result)
  }

  const run = async (fn) => {
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }

  const travel = (cardId) => (onTravel
    ? onTravel({ cardId, title: byId[cardId]?.title || '' })
    : run(async () => afterTravel(await travelTo(adventure.id, cardId))))
  const travelLink = (linkId) => (onTravel
    ? onTravel({ linkId })
    : run(async () => afterTravel(await travelByLink(adventure.id, linkId))))

  const changeArea = (areaName) => run(async () => {
    const result = await setArea(adventure.id, areaName)
    setData(result)
    if (result?.note) toast(result.note, 'ok')
  })

  const generateImage = (location) => run(async () => {
    const result = await api.generateLocationImage(adventure.id, location.id)
    toast(result.status === 'ready' ? 'Imagem pronta.' : 'Imagem em geração.', 'ok')
    await load()
  })

  const generateLocation = async () => {
    if (name.trim().length < 2) {
      toast('Digite o nome do local.')
      return
    }
    await run(async () => {
      const result = await api.generateLocation(adventure.id, {
        name: name.trim(), reference: reference.trim(), web_search: webSearch,
      })
      toast('Local criado e conectado ao mapa.', 'ok')
      setName('')
      setReference('')
      setShowGenerate(false)
      await load()
      if (result?.card?.id) setSelectedId(result.card.id)
    })
  }

  const selectFromList = (id) => {
    setSelectedId(id)
    setFocusKey({ id })
    setTab('map')
  }

  if (!open) return null
  const wide = shell.w >= 860
  const inspector = selected && (
    <Inspector
      location={selected}
      byId={byId}
      reachable={reachable}
      points={points}
      image={images[selected.id]}
      busy={busy}
      area={data?.area || ''}
      onArea={changeArea}
      onTravel={travel}
      onTravelLink={travelLink}
      onImage={generateImage}
      adventureId={adventure.id}
      canSetArt={canSetArt}
      onArtChanged={load}
      onSelect={setSelectedId}
      onClose={() => setSelectedId(null)}
    />
  )
  const tabButton = (key, label) => (
    <button
      type="button"
      role="tab"
      aria-selected={tab === key}
      onClick={() => setTab(key)}
      className={`rounded-md px-3 py-1.5 text-xs ${tab === key ? 'bg-accent-pri text-canvas' : 'bg-elevated text-secondary'}`}
    >
      {label}
    </button>
  )

  return (
    <div ref={shellRef} className="flex h-full min-h-0 flex-col bg-canvas text-primary">
      <div className="flex items-center justify-between gap-2 border-b border-subtle p-3">
        <div role="tablist" aria-label="Visão do mapa" className="flex gap-1">
          {tabButton('map', 'Mapa')}
          {tabButton('list', 'Lista')}
          {tabButton('journal', 'Diário de viagem')}
        </div>
        <div className="flex items-center gap-1">
          <button type="button" onClick={() => setShowGenerate((v) => !v)} className="rounded-md border border-accent-800 px-2 py-1 text-xs text-accent-pri">+ Local com IA</button>
          <button type="button" onClick={onClose} aria-label="Fechar mapa" className="flex min-h-11 min-w-11 items-center justify-center rounded-md text-secondary hover:bg-elevated">✕</button>
        </div>
      </div>
      {data?.progression && (
        <div className="border-b border-subtle px-3 py-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
              {current && <span className="font-medium text-primary">📍 {current.title}{data.area ? ` · ${data.area}` : ''}</span>}
              <span>Nível {data.progression.level}</span>
              <span>XP {data.progression.xp}</span>
            </div>
            <select aria-label="Tipo de mundo" value={worldType} onChange={(e) => changeWorldType(e.target.value)} className="rounded-md border border-subtle bg-surface px-2 py-1 text-xs text-secondary">
              <option value="real">Mundo real</option>
              <option value="fictional">Mundo fictício</option>
              <option value="franchise">Universo de história</option>
              <option value="alternate_history">História alternativa</option>
            </select>
          </div>
          <RealmPanel realms={data.realms} />
        </div>
      )}
      {showGenerate && (
        <div className="space-y-2 border-b border-subtle p-3">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Nome do local real ou fictício" aria-label="Nome do local" className="w-full rounded-lg border border-subtle bg-surface px-3 py-2 text-sm" />
          <textarea value={reference} onChange={(e) => setReference(e.target.value)} placeholder="Referência: cidade real, universo fictício, descrição ou detalhes visuais" aria-label="Referência do local" rows={2} className="w-full rounded-lg border border-subtle bg-surface px-3 py-2 text-sm" />
          <label className="flex items-center gap-2 text-xs text-secondary">
            <input type="checkbox" checked={webSearch} onChange={(e) => setWebSearch(e.target.checked)} />
            Pesquisar referência na internet
          </label>
          <button type="button" onClick={generateLocation} disabled={busy} className="rounded-md bg-accent-pri px-3 py-1.5 text-xs text-canvas disabled:opacity-40">Gerar e conectar</button>
        </div>
      )}
      <div className="relative min-h-0 flex-1">
        {loading && !data && <p className="p-3 text-xs text-muted">Carregando mapa…</p>}
        {data && tab === 'map' && (
          locations.length ? (
            <div className="flex h-full min-h-0">
              <div className="relative min-w-0 flex-1">
                <Territory
                  locations={locations}
                  seed={data.terrain_seed}
                  currentId={current?.id}
                  selectedId={selectedId}
                  reachable={reachable}
                  images={images}
                  onSelect={setSelectedId}
                  focusKey={focusKey}
                />
                {!wide && inspector && (
                  <div className="absolute inset-x-0 bottom-0 max-h-[58%] overflow-hidden rounded-t-2xl border-t border-subtle bg-canvas shadow-2xl">
                    {inspector}
                  </div>
                )}
              </div>
              {wide && inspector && (
                <aside className="w-80 shrink-0 border-l border-subtle bg-canvas">{inspector}</aside>
              )}
            </div>
          ) : (
            <div className="m-3 rounded-xl border border-dashed border-subtle p-6 text-center text-sm text-muted">
              Nenhum local no mapa. Crie um local com IA para começar.
            </div>
          )
        )}
        {data && tab === 'list' && (
          <div className="h-full overflow-y-auto p-3">
            <PlaceList locations={locations} reachable={reachable} points={points} selectedId={selectedId} onSelect={selectFromList} onTravel={travel} busy={busy} />
          </div>
        )}
        {data && tab === 'journal' && (
          <div className="h-full overflow-y-auto p-3"><JournalList entries={entries} /></div>
        )}
      </div>
    </div>
  )
}
