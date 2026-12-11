// Elenco de vozes do mundo com filtro por etiqueta (gênero, idade, tom).
// Passe `voices` e `groups` já lidos, ou `scope` + `id` para ele buscar.
// Mundo sem vozes declaradas: não mostra nada. `voiceId` é a voz do mundo
// ligada à ficha (duas podem usar a mesma voz do servidor); `onVoices` recebe
// o elenco quando ele chega.
import { useEffect, useState } from 'react'
import { getWorldVoices } from '../api/soundtrack.js'
import { emptyFilterText, filterVoices, isChosen, linkedVoiceId, tagGroups, toggleTag, voiceTitle } from './worldVoiceView.js'

const chip = 'rounded-full border px-2 py-0.5 text-[11px]'
const off = 'border-zinc-700 text-zinc-300 hover:bg-zinc-800'
const on = 'border-emerald-600 bg-emerald-900/40 text-emerald-200'

export default function WorldVoicePicker({
  scope = 'adventure', id = '', voices: given, groups: givenGroups, value = '', mode = 'voice', disabled = false, onPick,
  voiceId = '', onVoices,
}) {
  const [fetched, setFetched] = useState(null)
  const [selected, setSelected] = useState([])

  useEffect(() => {
    if (given || !id) return undefined
    const controller = new AbortController()
    getWorldVoices(scope, id, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return
        setFetched(data)
        onVoices?.(data?.voices || [])
      })
      .catch(() => { /* sem elenco: o seletor comum continua valendo */ })
    return () => controller.abort()
  }, [given, scope, id])

  const voices = given || fetched?.voices || []
  if (voices.length === 0) return null
  const groups = tagGroups(voices, givenGroups || fetched?.tag_groups || {})
  const shown = filterVoices(voices, selected)
  const linked = mode === 'voice' ? linkedVoiceId(voices, value, voiceId) : ''

  return (
    <div className="flex w-full flex-col gap-1.5" role="group" aria-label="Vozes do mundo">
      <span className="text-xs font-semibold uppercase tracking-wide text-muted">Vozes do mundo</span>
      {groups.map((group) => (
        <div key={group.id} className="flex flex-wrap items-center gap-1" role="group" aria-label={`Filtrar por ${group.label.toLowerCase()}`}>
          <span className="text-[11px] text-zinc-500">{group.label}:</span>
          {group.tags.map((tag) => (
            <button
              key={tag}
              type="button"
              aria-pressed={selected.includes(tag)}
              onClick={(event) => { event.preventDefault(); setSelected((current) => toggleTag(current, tag)) }}
              className={`${chip} ${selected.includes(tag) ? on : off}`}
            >
              {tag}
            </button>
          ))}
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-1">
        {shown.map((voice) => {
          const chosen = isChosen(voice, value, mode, linked)
          return (
            <button
              key={voice.id}
              type="button"
              disabled={disabled}
              aria-pressed={chosen}
              title={voiceTitle(voice)}
              onClick={(event) => { event.preventDefault(); onPick?.(chosen && mode === 'id' ? null : voice) }}
              className={`rounded-lg border px-2 py-1 text-xs disabled:opacity-40 ${chosen ? on : off}`}
            >
              {voice.name}
            </button>
          )
        })}
        {shown.length === 0 && <span className="text-[11px] text-zinc-500">{emptyFilterText(selected)}</span>}
      </div>
    </div>
  )
}
