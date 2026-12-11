// Imagem de uma ficha de personagem ou de lugar no editor de cenário: gerar,
// enviar ou escolher da galeria, antes de existir aventura.
import { useRef, useState } from 'react'
import { fetchMediaImage } from '../api/media.js'
import GalleryThumb from './GalleryThumb.jsx'
import ImagePicker from './ImagePicker.jsx'
import WorldVoicePicker from './WorldVoicePicker.jsx'
import { cardMediaKind, isActive, jobForCard, jobStatusText, queueRows, queueSummary } from './scenarioMediaView.js'

const btn = 'rounded-lg border border-zinc-700 px-2.5 py-1 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-40'

export default function ScenarioCardMedia({ card, media, busy = false, onPatch }) {
  const inputRef = useRef(null)
  const [picking, setPicking] = useState(false)
  const kind = cardMediaKind(card.type)
  if (!kind) return null
  const what = kind === 'location' ? 'Ilustração do lugar' : 'Retrato'
  if (!media?.scenarioId) {
    return <p className="mt-2 text-[11px] text-zinc-500">{what}: salve o cenário para gerar ou enviar a imagem.</p>
  }
  const job = jobForCard(media.jobs, card.title)
  const waiting = isActive(job)
  const named = Boolean((card.title || '').trim())
  const locked = busy || waiting || !named

  return (
    <div className="mt-2 flex flex-wrap items-center gap-2">
      {/* Voz do mundo: o id fica na ficha e vira a voz quando a aventura nasce. */}
      {kind === 'portrait' && (media.voices || []).length > 0 && (
        <WorldVoicePicker
          voices={media.voices}
          groups={media.voiceGroups}
          value={card.voice_id || ''}
          mode="id"
          disabled={busy}
          onPick={(voice) => onPatch({ voice_id: voice ? voice.id : null })}
        />
      )}
      {card.image_id ? (
        <GalleryThumb
          imageId={card.image_id}
          fetcher={fetchMediaImage}
          alt={`${what} de ${card.title || 'ficha'}`}
          className={`shrink-0 rounded-md border border-zinc-700 ${kind === 'location' ? 'h-12 w-20' : 'h-14 w-12'}`}
        />
      ) : (
        <span className="text-[11px] text-zinc-500">{what}: sem imagem.</span>
      )}
      <button type="button" disabled={locked} onClick={() => media.request(card, { mode: 'generate' })} className={btn}>
        {card.image_id ? 'Gerar outra' : 'Gerar imagem'}
      </button>
      <button type="button" disabled={locked} onClick={() => inputRef.current?.click()} className={btn}>Enviar</button>
      <button type="button" disabled={locked} onClick={() => setPicking(true)} className={btn}>Da galeria</button>
      {card.image_id && (
        <button type="button" disabled={busy} onClick={() => onPatch({ image_id: null })} className={btn}>
          Tirar imagem
        </button>
      )}
      {waiting && (
        <button type="button" onClick={() => media.cancel(job.id)} className={btn}>Cancelar</button>
      )}
      {job && (waiting || job.status === 'error') && (
        <span className={`text-[11px] ${job.status === 'error' ? 'text-red-400' : 'text-zinc-400'}`} role="status">
          {jobStatusText(job)}
        </span>
      )}
      {!named && <span className="text-[11px] text-zinc-500">Dê um título à ficha primeiro.</span>}
      <input
        ref={inputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) media.request(card, { mode: 'upload', file })
        }}
      />
      {picking && (
        <ImagePicker
          title={`${what} de ${card.title}`}
          kind={kind === 'location' ? 'location' : 'portrait'}
          onClose={() => setPicking(false)}
          onPick={(item) => {
            setPicking(false)
            media.request(card, { mode: 'image_id', imageId: item.id })
          }}
        />
      )}
    </div>
  )
}

// Fila visível enquanto o autor continua editando.
export function ScenarioMediaQueue({ media }) {
  if (!media?.scenarioId) return null
  const rows = queueRows(media.jobs)
  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-800/40 p-3" aria-label="Fila de imagens do mundo">
      <p className="text-xs text-zinc-400" role="status">{queueSummary(media.jobs)}</p>
      {rows.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1">
          {rows.map((row) => (
            <li key={row.id} className="flex items-center justify-between gap-2 text-xs">
              <span className="min-w-0 truncate text-zinc-300">
                {row.kind} · {row.title}
              </span>
              <span className="flex shrink-0 items-center gap-2">
                <span className={row.status === 'error' ? 'text-red-400' : row.status === 'done' ? 'text-emerald-400' : 'text-zinc-400'}>
                  {row.text}
                </span>
                {row.cancelable && (
                  <button type="button" onClick={() => media.cancel(row.id)} className="text-zinc-400 underline hover:text-zinc-200">
                    cancelar
                  </button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
