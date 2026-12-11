// Vozes do mundo no editor de cenário: o elenco de vozes que as fichas e os
// personagens prontos podem usar. Lista, adiciona, renomeia, escolhe a voz do
// servidor, a velocidade e as etiquetas, toca uma amostra e remove.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { getWorldVoices, putWorldVoices } from '../api/soundtrack.js'
import NpcVoicePreview from './drawer/NpcVoicePreview.jsx'
import {
  canAdd, countText, isDirty, MAX_VOICES, newRow, parseTags, patchRow, payload, removeRow, rowProblems,
  rowsFromVoices, sampleDescription, serverVoiceOptions, SPEED_MAX, SPEED_MIN, SPEED_STEP, speedText,
  tagChoices, toggleRowTag,
} from './worldVoicesEditorView.js'

const DEFAULT_OPTIONS = ['M1', 'M2', 'M3', 'F1', 'F2', 'F3'].map((id) => ({ id, name: id }))
const inputCls = 'min-w-0 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-sm text-zinc-100'
const chip = 'rounded-full border px-2 py-0.5 text-[11px]'
const chipOff = 'border-zinc-700 text-zinc-300 hover:bg-zinc-800'
const chipOn = 'border-emerald-600 bg-emerald-900/40 text-emerald-200'

export default function WorldVoicesPanel({ scenarioId, onChange }) {
  const [saved, setSaved] = useState(null)
  const [rows, setRows] = useState([])
  const [groups, setGroups] = useState({})
  const [unknown, setUnknown] = useState([])
  const [options, setOptions] = useState(DEFAULT_OPTIONS)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')

  function accept(data) {
    const next = rowsFromVoices(data.voices)
    setSaved(next)
    setRows(next)
    setGroups(data.tag_groups || {})
    setUnknown(data.unknown_voices || [])
  }

  useEffect(() => {
    const controller = new AbortController()
    getWorldVoices('scenario', scenarioId, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) accept(data) })
      .catch((err) => { if (!controller.signal.aborted) setError(err.message) })
    api.voice.list({ signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return
        const presets = data.voices?.map((id) => ({ id, name: id })) ?? DEFAULT_OPTIONS
        setOptions([...presets, ...(data.cloned || [])])
      })
      .catch(() => { /* servidor de voz fora: ficam os presets */ })
    return () => controller.abort()
  }, [scenarioId])

  const problems = rowProblems(rows)
  const dirty = saved !== null && isDirty(rows, saved)
  const blocked = Object.keys(problems).length > 0
  const patch = (key, change) => { setNote(''); setRows((current) => patchRow(current, key, change)) }

  async function save(event) {
    event.preventDefault()
    if (busy || blocked || !dirty) return
    setBusy(true)
    setError('')
    setNote('')
    try {
      const data = await putWorldVoices(scenarioId, payload(rows))
      accept(data)
      setNote((data.removed || []).length
        ? 'Vozes gravadas. As fichas que usavam uma voz removida ficaram sem voz do mundo.'
        : 'Vozes gravadas.')
      onChange?.()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="world-voices">
      <h2 className="text-sm font-semibold">Vozes do mundo{saved ? ` (${rows.length})` : ''}</h2>
      <p className="mt-1 text-xs text-zinc-500">
        O elenco de vozes deste mundo. Cada ficha de personagem pode usar uma delas; a fala sai na voz e na
        velocidade escolhidas aqui. As etiquetas servem de filtro na hora de escolher a voz.
      </p>
      {error && <p role="alert" className="mt-2 text-sm text-red-400">{error}</p>}
      {saved === null && !error && <p className="mt-3 text-xs text-zinc-500">Carregando as vozes…</p>}
      {saved !== null && (
        <form onSubmit={save} className="mt-3 flex flex-col gap-3">
          {rows.length === 0 && <p className="text-xs text-zinc-500">{countText(rows)}</p>}
          <ul className="flex flex-col gap-3">
            {rows.map((row) => {
              const choices = tagChoices(groups, row.tags)
              const missing = row.id && unknown.includes(row.id) && !options.some((item) => item.id === row.voice)
              return (
                <li key={row.key} className="rounded-lg border border-zinc-800 p-3" data-testid="world-voice-row">
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      value={row.name}
                      maxLength={60}
                      onChange={(event) => patch(row.key, { name: event.target.value })}
                      placeholder="Nome da voz"
                      aria-label="Nome da voz"
                      className={`${inputCls} flex-1 basis-40`}
                    />
                    <select
                      value={row.voice}
                      onChange={(event) => patch(row.key, { voice: event.target.value })}
                      aria-label={`Voz do servidor de ${row.name || 'voz nova'}`}
                      className={`${inputCls} basis-32 sm:max-w-[14rem]`}
                    >
                      {!row.voice && <option value="">Escolha a voz</option>}
                      {serverVoiceOptions(options, row.voice).map((item) => (
                        <option key={item.id} value={item.id}>{item.name}</option>
                      ))}
                    </select>
                    <NpcVoicePreview voice={row.voice} name={row.name} description={sampleDescription(row)} speed={row.speed} />
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => { setNote(''); setRows((current) => removeRow(current, row.key)) }}
                      aria-label={`Remover a voz ${row.name || 'nova'}`}
                      className="shrink-0 text-xs text-red-400 hover:underline disabled:opacity-50"
                    >
                      Remover
                    </button>
                  </div>
                  <label className="mt-2 flex flex-wrap items-center gap-2 text-xs text-zinc-400">
                    <span className="shrink-0">Velocidade</span>
                    <input
                      type="range"
                      min={SPEED_MIN}
                      max={SPEED_MAX}
                      step={SPEED_STEP}
                      value={row.speed}
                      onChange={(event) => patch(row.key, { speed: Number(event.target.value) })}
                      aria-label={`Velocidade de ${row.name || 'voz nova'}`}
                      aria-valuetext={speedText(row.speed)}
                      className="min-w-0 flex-1 accent-emerald-600 sm:max-w-xs"
                    />
                    <span className="w-12 shrink-0 text-right tabular-nums text-zinc-200">{speedText(row.speed)}</span>
                    {row.speed !== 1 && (
                      <button type="button" onClick={() => patch(row.key, { speed: 1 })} className="shrink-0 text-zinc-400 hover:underline">
                        Voltar a 1×
                      </button>
                    )}
                  </label>
                  <div className="mt-2 flex flex-wrap items-center gap-1" role="group" aria-label={`Etiquetas de ${row.name || 'voz nova'}`}>
                    {choices.map((tag) => (
                      <button
                        key={tag}
                        type="button"
                        aria-pressed={row.tags.includes(tag)}
                        onClick={() => patch(row.key, { tags: toggleRowTag(row.tags, tag) })}
                        className={`${chip} ${row.tags.includes(tag) ? chipOn : chipOff}`}
                      >
                        {tag}
                      </button>
                    ))}
                    <TagInput onAdd={(tags) => patch(row.key, { tags: parseTags([...row.tags, ...tags].join(',')) })} />
                  </div>
                  {problems[row.key] && <p className="mt-2 text-xs text-amber-400">{problems[row.key]}</p>}
                  {missing && !problems[row.key] && (
                    <p className="mt-2 text-xs text-amber-400">
                      O servidor de voz não tem mais esta voz. Escolha outra para a fala sair.
                    </p>
                  )}
                </li>
              )
            })}
          </ul>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy || !canAdd(rows)}
              onClick={() => { setNote(''); setRows((current) => [...current, newRow(options)]) }}
              className="rounded-lg border border-zinc-700 px-3 py-1.5 text-sm text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
            >
              Adicionar voz
            </button>
            <button
              disabled={busy || blocked || !dirty}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              {busy ? 'Gravando…' : 'Salvar vozes'}
            </button>
            {dirty && (
              <button type="button" disabled={busy} onClick={() => { setRows(saved); setError(''); setNote('') }} className="text-xs text-zinc-400 hover:underline">
                Desfazer mudanças
              </button>
            )}
            {!canAdd(rows) && <span className="text-xs text-zinc-500">Limite de {MAX_VOICES} vozes.</span>}
            {note && <span role="status" className="text-xs text-zinc-400">{note}</span>}
          </div>
        </form>
      )}
    </section>
  )
}

// Etiqueta escrita à mão: Enter ou vírgula adiciona.
function TagInput({ onAdd }) {
  const [text, setText] = useState('')
  const commit = () => {
    const tags = parseTags(text)
    if (tags.length) onAdd(tags)
    setText('')
  }
  return (
    <input
      value={text}
      maxLength={60}
      onChange={(event) => setText(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ',') {
          event.preventDefault()
          commit()
        }
      }}
      onBlur={commit}
      placeholder="outra etiqueta"
      aria-label="Outra etiqueta"
      className="w-28 rounded-full border border-zinc-700 bg-zinc-950 px-2 py-0.5 text-[11px] text-zinc-100"
    />
  )
}
