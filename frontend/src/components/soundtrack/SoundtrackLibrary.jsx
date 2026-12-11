// Biblioteca de faixas de uma campanha ou de um mundo: enviar, ouvir,
// renomear, escolher quando toca, baixar e apagar. Com modelo de música
// ligado no servidor, também pede tomadas geradas; sem ele, explica como
// enviar faixas. Os temas embutidos saem em WAV, montados no navegador.

import { useCallback, useEffect, useRef, useState } from 'react'
import { Download, Pause, Pencil, Play, Trash2, Upload, Wand2 } from 'lucide-react'
import {
  deleteTrack,
  fetchTrackFile,
  generateTrack,
  getMusicSettings,
  getSoundtrack,
  patchTrack,
  putMusicSettings,
  uploadTrack,
} from '../../api/soundtrack.js'
import { THEMES } from './soundtrackMusic.js'
import {
  PLACE_PREFIX,
  USES,
  formatDuration,
  generationHelp,
  placeUse,
  sortTracks,
  useLabel,
  useSelectValue,
} from './soundtrackAuto.js'
import { fileProblem, formatBytes } from './soundtrackStore.js'
import { fileSafe, saveBlob, themeWav } from './soundtrackWav.js'

const field = 'min-h-9 min-w-0 rounded-lg border border-zinc-700 bg-zinc-800 px-2 py-1.5 text-sm text-zinc-100 outline-none focus:border-emerald-600'
const ghost = 'inline-flex min-h-9 items-center gap-1 rounded-lg border border-zinc-700 px-2.5 py-1 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50'
const EXT = { 'audio/mpeg': '.mp3', 'audio/ogg': '.ogg', 'audio/wav': '.wav', 'audio/mp4': '.m4a', 'audio/aac': '.aac', 'audio/flac': '.flac', 'audio/webm': '.webm' }

function errorText(error, fallback) {
  return error?.message || fallback
}

// Duração do arquivo, medida pelo navegador. null se ele não souber.
function measureDuration(file) {
  return new Promise((resolve) => {
    let url = ''
    const done = (value) => {
      if (url) URL.revokeObjectURL(url)
      resolve(Number.isFinite(value) && value > 0 ? Math.round(value * 100) / 100 : null)
    }
    try {
      const audio = new Audio()
      url = URL.createObjectURL(file)
      audio.preload = 'metadata'
      audio.onloadedmetadata = () => done(audio.duration)
      audio.onerror = () => done(null)
      setTimeout(() => done(null), 4000)
      audio.src = url
    } catch {
      done(null)
    }
  })
}

function UseSelect({ value, onChange, disabled, label }) {
  return (
    <select
      value={useSelectValue(value)}
      disabled={disabled}
      aria-label={label}
      onChange={(event) => onChange(event.target.value)}
      className={`${field} max-w-full`}
    >
      <option value="">Guardar sem uso</option>
      {USES.map((use) => <option key={use.id} value={use.id}>{use.label}</option>)}
      <option value="local">Um lugar…</option>
    </select>
  )
}

function TrackRow({ track, editable, busy, playing, onPreview, onPatch, onDelete, onDownload }) {
  const [name, setName] = useState(null)
  const [place, setPlace] = useState(null)
  const [confirming, setConfirming] = useState(false)
  const placeName = track.use.startsWith(PLACE_PREFIX) ? track.use.slice(PLACE_PREFIX.length) : ''

  const pickUse = (value) => {
    if (value === 'local') setPlace(placeName)
    else {
      setPlace(null)
      onPatch(track, { use: value })
    }
  }
  const savePlace = () => {
    const use = placeUse(place)
    if (!use) return
    setPlace(null)
    onPatch(track, { use })
  }
  const saveName = () => {
    const next = String(name || '').trim()
    setName(null)
    if (next && next !== track.name) onPatch(track, { name: next })
  }

  return (
    <li className="flex flex-col gap-1.5 rounded-lg border border-zinc-800 bg-zinc-900/60 p-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => onPreview(track)}
          aria-label={playing ? `Parar ${track.name}` : `Ouvir ${track.name}`}
          title={playing ? 'Parar' : 'Ouvir'}
          className={`${ghost} ${playing ? 'border-emerald-600 text-emerald-200' : ''}`}
        >
          {playing ? <Pause size={13} aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
        </button>
        {name === null ? (
          <span className="min-w-0 flex-1 truncate text-sm text-zinc-100" title={track.name}>{track.name}</span>
        ) : (
          <input
            autoFocus
            value={name}
            maxLength={80}
            aria-label={`Novo nome de ${track.name}`}
            onChange={(event) => setName(event.target.value)}
            onBlur={saveName}
            onKeyDown={(event) => {
              if (event.key === 'Enter') saveName()
              if (event.key === 'Escape') {
                event.stopPropagation()
                setName(null)
              }
            }}
            className={`${field} flex-1`}
          />
        )}
        <span className="shrink-0 text-[11px] text-zinc-500">
          {[formatDuration(track.duration), track.size ? formatBytes(track.size) : '', track.source === 'generated' ? 'gerada' : '']
            .filter(Boolean).join(' · ')}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        {editable ? (
          <UseSelect value={track.use} disabled={busy} label={`Quando ${track.name} toca`} onChange={pickUse} />
        ) : (
          <span className="rounded-full border border-zinc-700 px-2 py-0.5 text-[11px] text-zinc-300">{useLabel(track.use)}</span>
        )}
        {editable && placeName && place === null && (
          <span className="text-[11px] text-zinc-400">{placeName}</span>
        )}
        <span className="ml-auto flex flex-wrap items-center gap-1.5">
          {editable && name === null && (
            <button type="button" className={ghost} disabled={busy} onClick={() => setName(track.name)}>
              <Pencil size={12} aria-hidden="true" /> Renomear
            </button>
          )}
          <button type="button" className={ghost} onClick={() => onDownload(track)}>
            <Download size={12} aria-hidden="true" /> Baixar
          </button>
          {editable && !confirming && (
            <button type="button" className={`${ghost} hover:border-red-700 hover:text-red-300`} disabled={busy} onClick={() => setConfirming(true)}>
              <Trash2 size={12} aria-hidden="true" /> Apagar
            </button>
          )}
        </span>
      </div>
      {place !== null && (
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            autoFocus
            value={place}
            maxLength={80}
            placeholder="Nome do lugar, como está no mapa"
            aria-label={`Lugar em que ${track.name} toca`}
            onChange={(event) => setPlace(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter') savePlace() }}
            className={`${field} flex-1`}
          />
          <button type="button" className={ghost} disabled={!placeUse(place)} onClick={savePlace}>Salvar lugar</button>
          <button type="button" className={ghost} onClick={() => setPlace(null)}>Cancelar</button>
        </div>
      )}
      {confirming && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-red-200" role="alert">
          <span>Apagar “{track.name}”? O arquivo some do servidor.</span>
          <button type="button" className={`${ghost} border-red-700 text-red-200`} onClick={() => { setConfirming(false); onDelete(track) }}>
            Apagar
          </button>
          <button type="button" className={ghost} onClick={() => setConfirming(false)}>Manter</button>
        </div>
      )}
    </li>
  )
}

export default function SoundtrackLibrary({ scope = 'adventure', id, onChanged }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [upload, setUpload] = useState({ use: '', place: '' })
  const [gen, setGen] = useState({ prompt: '', name: '', seconds: 60 })
  const [previewId, setPreviewId] = useState('')
  // Só o admin vê e grava o endereço do modelo de música.
  const [settings, setSettings] = useState(null)
  const [endpoint, setEndpoint] = useState('')
  const inputRef = useRef(null)
  const audioRef = useRef(null)
  const urlRef = useRef('')
  const onChangedRef = useRef(onChanged)
  onChangedRef.current = onChanged

  const load = useCallback(async ({ quiet = false } = {}) => {
    if (!id) return
    try {
      const next = await getSoundtrack(scope, id)
      setData(next)
      if (!quiet) setError('')
    } catch (err) {
      if (!quiet) setError(errorText(err, 'Não foi possível carregar as faixas.'))
    }
  }, [scope, id])

  useEffect(() => {
    setData(null)
    load()
  }, [load])

  useEffect(() => {
    let alive = true
    getMusicSettings().then((next) => {
      if (!alive) return
      setSettings(next)
      setEndpoint(next.endpoint || '')
    }).catch(() => {})
    return () => {
      alive = false
    }
  }, [])

  // Tomada em andamento: relê até ficar pronta.
  const waiting = (data?.jobs || []).some((job) => job.status === 'pending' || job.status === 'running')
  useEffect(() => {
    if (!waiting) return undefined
    const timer = setInterval(() => load({ quiet: true }).then(() => onChangedRef.current?.()), 4000)
    return () => clearInterval(timer)
  }, [waiting, load])

  const stopPreview = useCallback(() => {
    try { audioRef.current?.pause() } catch { /* já parado */ }
    audioRef.current = null
    if (urlRef.current) URL.revokeObjectURL(urlRef.current)
    urlRef.current = ''
    setPreviewId('')
  }, [])
  useEffect(() => stopPreview, [stopPreview])

  const preview = async (track) => {
    if (previewId === track.id) {
      stopPreview()
      return
    }
    stopPreview()
    setPreviewId(track.id)
    try {
      const blob = await fetchTrackFile(track.id)
      const audio = new Audio()
      urlRef.current = URL.createObjectURL(blob)
      audio.src = urlRef.current
      audio.onended = () => stopPreview()
      audioRef.current = audio
      await audio.play()
    } catch (err) {
      stopPreview()
      setNote(errorText(err, 'O navegador não conseguiu tocar essa faixa.'))
    }
  }

  const changed = async () => {
    await load({ quiet: true })
    onChangedRef.current?.()
  }

  const run = async (work, failure) => {
    setBusy(true)
    setNote('')
    try {
      await work()
      await changed()
    } catch (err) {
      setNote(errorText(err, failure))
    } finally {
      setBusy(false)
    }
  }

  const onPick = async (event) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    const problem = fileProblem(file)
    if (problem) {
      setNote(problem)
      return
    }
    const use = upload.use === 'local' ? placeUse(upload.place) : upload.use
    if (upload.use === 'local' && !use) {
      setNote('Escreva o nome do lugar antes de enviar.')
      return
    }
    await run(async () => {
      const duration = await measureDuration(file)
      await uploadTrack(scope, id, file, { name: file.name.replace(/\.[^.]+$/, ''), use, duration })
      setUpload({ use: '', place: '' })
    }, 'Não foi possível enviar a faixa.')
  }

  const download = async (track) => {
    try {
      const blob = await fetchTrackFile(track.id)
      saveBlob(blob, `${fileSafe(track.name)}${EXT[track.mime] || ''}`)
    } catch (err) {
      setNote(errorText(err, 'Não foi possível baixar a faixa.'))
    }
  }

  const downloadTheme = (themeId) => {
    try {
      const wav = themeWav(themeId)
      saveBlob(new Blob([wav.bytes], { type: 'audio/wav' }), wav.name)
    } catch (err) {
      setNote(errorText(err, 'Não foi possível montar o arquivo.'))
    }
  }

  const saveEndpoint = () => run(async () => {
    const next = await putMusicSettings(endpoint.trim())
    setSettings(next)
    setEndpoint(next.endpoint || '')
  }, 'Não foi possível salvar o endereço.')

  const askTake = () => run(async () => {
    await generateTrack(scope, id, { prompt: gen.prompt, name: gen.name, seconds: Number(gen.seconds) || null })
    setGen((current) => ({ ...current, name: '' }))
  }, 'Não foi possível pedir a música.')

  const editable = scope === 'scenario' || Boolean(data?.can_edit)
  const tracks = sortTracks(data?.tracks)
  const worldTracks = scope === 'adventure' ? sortTracks(data?.world_tracks) : []
  const rowProps = {
    busy,
    onPreview: preview,
    onDownload: download,
    onPatch: (track, patch) => run(() => patchTrack(track.id, patch), 'Não foi possível salvar.'),
    onDelete: (track) => run(async () => {
      if (previewId === track.id) stopPreview()
      await deleteTrack(track.id)
    }, 'Não foi possível apagar.'),
  }

  return (
    <div className="flex flex-col gap-3 text-sm text-zinc-200">
      {error && <p className="text-xs text-red-300" role="alert">{error}</p>}
      {note && <p className="text-xs text-emerald-200" role="status">{note}</p>}

      <section className="flex flex-col gap-2" aria-label={scope === 'scenario' ? 'Faixas do mundo' : 'Faixas desta campanha'}>
        <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">
          {scope === 'scenario' ? 'Faixas do mundo' : 'Faixas desta campanha'}
        </h3>
        {editable && (
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              ref={inputRef}
              type="file"
              accept="audio/*,.mp3,.ogg,.oga,.opus,.wav,.m4a,.aac,.flac,.webm"
              className="hidden"
              tabIndex={-1}
              aria-hidden="true"
              onChange={onPick}
            />
            <UseSelect
              value={upload.use === 'local' ? `${PLACE_PREFIX}x` : upload.use}
              disabled={busy}
              label="Quando a faixa nova toca"
              onChange={(value) => setUpload((current) => ({ ...current, use: value }))}
            />
            {upload.use === 'local' && (
              <input
                value={upload.place}
                maxLength={80}
                placeholder="Nome do lugar"
                aria-label="Lugar da faixa nova"
                onChange={(event) => setUpload((current) => ({ ...current, place: event.target.value }))}
                className={`${field} flex-1`}
              />
            )}
            <button type="button" className={`${ghost} border-emerald-700 text-emerald-200`} disabled={busy} onClick={() => inputRef.current?.click()}>
              <Upload size={13} aria-hidden="true" /> {busy ? 'Enviando…' : 'Enviar faixa'}
            </button>
          </div>
        )}
        {data && tracks.length === 0 && (
          <p className="text-xs text-zinc-500">
            {editable ? 'Nenhuma faixa ainda. Envie um arquivo de áudio de até 40 MB e escolha quando ele toca.' : 'Nenhuma faixa nesta campanha.'}
          </p>
        )}
        {!data && !error && <p className="text-xs text-zinc-500">Carregando…</p>}
        <ul className="flex flex-col gap-1.5">
          {tracks.map((track) => (
            <TrackRow key={track.id} track={track} editable={editable} playing={previewId === track.id} {...rowProps} />
          ))}
        </ul>
      </section>

      {worldTracks.length > 0 && (
        <section className="flex flex-col gap-2" aria-label="Faixas do mundo">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Faixas do mundo</h3>
          <p className="text-xs text-zinc-500">Vêm com o mundo. Uma faixa da campanha com o mesmo uso toca no lugar delas.</p>
          <ul className="flex flex-col gap-1.5">
            {worldTracks.map((track) => (
              <TrackRow key={track.id} track={track} editable={false} playing={previewId === track.id} {...rowProps} />
            ))}
          </ul>
        </section>
      )}

      {data && editable && (
        <section className="flex flex-col gap-2" aria-label="Música gerada">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Música gerada</h3>
          <p className="text-xs text-zinc-500">{generationHelp(data.generation)}</p>
          {settings?.can_configure && (
            <div className="flex flex-wrap items-center gap-1.5">
              <input
                value={endpoint}
                maxLength={400}
                placeholder="http://127.0.0.1:8000/generate"
                aria-label="Endereço do modelo de música"
                onChange={(event) => setEndpoint(event.target.value)}
                className={`${field} flex-1`}
              />
              <button type="button" className={ghost} disabled={busy || endpoint.trim() === (settings.endpoint || '')} onClick={saveEndpoint}>
                Salvar endereço
              </button>
              <p className="w-full text-[11px] text-zinc-500">
                Endereço do modelo local de música, para o servidor todo. Deixe vazio para desligar.
              </p>
            </div>
          )}
          {data.generation && (
            <>
              <textarea
                value={gen.prompt}
                rows={2}
                maxLength={600}
                placeholder="Ex.: alaúde lento e flauta, taverna à noite"
                aria-label="Descrição da música"
                onChange={(event) => setGen((current) => ({ ...current, prompt: event.target.value }))}
                className={`${field} resize-y`}
              />
              <div className="flex flex-wrap items-center gap-1.5">
                <input
                  value={gen.name}
                  maxLength={80}
                  placeholder="Nome da tomada"
                  aria-label="Nome da tomada"
                  onChange={(event) => setGen((current) => ({ ...current, name: event.target.value }))}
                  className={`${field} flex-1`}
                />
                <label className="flex items-center gap-1 text-xs text-zinc-400">
                  <input
                    type="number"
                    min="5"
                    max="300"
                    value={gen.seconds}
                    aria-label="Duração em segundos"
                    onChange={(event) => setGen((current) => ({ ...current, seconds: event.target.value }))}
                    className={`${field} w-20`}
                  />
                  s
                </label>
                <button type="button" className={`${ghost} border-emerald-700 text-emerald-200`} disabled={busy || !gen.prompt.trim()} onClick={askTake}>
                  <Wand2 size={13} aria-hidden="true" /> Gerar tomada
                </button>
              </div>
              <ul className="flex flex-col gap-1 text-xs">
                {(data.jobs || []).filter((job) => job.status !== 'done').map((job) => (
                  <li key={job.id} className={job.status === 'error' ? 'text-red-300' : 'text-zinc-400'}>
                    {job.name || 'Tomada'}: {job.status === 'error' ? (job.error || 'falhou') : job.status === 'canceled' ? 'cancelada' : 'na fila…'}
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      )}

      <section className="flex flex-col gap-2" aria-label="Temas do jogo">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Temas do jogo</h3>
        <ul className="flex flex-col gap-1.5">
          {THEMES.map((theme) => (
            <li key={theme.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-900/60 p-2">
              <span className="min-w-0 flex-1 truncate">{theme.title} <span className="text-xs text-zinc-500">{theme.mood}</span></span>
              <button type="button" className={ghost} onClick={() => downloadTheme(theme.id)}>
                <Download size={12} aria-hidden="true" /> Baixar WAV
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
