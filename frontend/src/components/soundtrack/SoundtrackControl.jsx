// Botão "Trilha" da cena: liga/desliga, volume, tema offline, faixas do
// servidor (da campanha e do mundo) e arquivo do jogador. Preferência por
// campanha, só neste navegador. Silêncio até o jogador ligar; para ao sair
// da cena; abaixa quando uma voz fala.
//
// "Automática" segue a cena: o servidor diz a faixa de agora (gatilho,
// combate, lugar, criação de personagem) e a troca cruza as duas músicas.
// Sem faixa para a cena toca um tema embutido: `sceneTheme`, se quem monta o
// controle escolheu um pela cena; senão o tema do uso.

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Download, ListMusic, Music, Trash2, Upload } from 'lucide-react'
import { fetchTrackFile, getSoundtrack } from '../../api/soundtrack.js'
import { VOICE_EVENT, voicesActive } from '../../pcmStream.js'
import Modal from '../Modal.jsx'
import { btnSecondary } from '../modalUi.jsx'
import SoundtrackLibrary from './SoundtrackLibrary.jsx'
import { applyTurnMusic, chooseSource, sourceKey, sourceLine } from './soundtrackAuto.js'
import { DEFAULT_THEME, THEMES } from './soundtrackMusic.js'
import { createSoundtrackPlayer } from './soundtrackPlayer.js'
import {
  AUTO_THEME,
  FILE_THEME,
  fileProblem,
  formatBytes,
  hasPrefs,
  loadFile,
  loadPrefs,
  removeFile,
  saveFile,
  savePrefs,
  trackIdOf,
  trackTheme,
} from './soundtrackStore.js'
import { fileSafe, saveBlob, themeWav } from './soundtrackWav.js'
import './SoundtrackControl.css'

const AUDIBLE_RMS = 0.002
const REFRESH_MS = 30000
const LIVE_DEBOUNCE_MS = 700
const BLOB_CACHE = 6
const TRACK_EXT = { 'audio/mpeg': '.mp3', 'audio/ogg': '.ogg', 'audio/wav': '.wav', 'audio/mp4': '.m4a', 'audio/aac': '.aac', 'audio/flac': '.flac', 'audio/webm': '.webm' }

function allTracks(library) {
  return [...(library?.tracks || []), ...(library?.world_tracks || [])]
}

export function statusText(status, { ducked = false, enabled = false } = {}) {
  if (!enabled) return 'Desligada. Nada toca até você ligar.'
  if (status === 'playing') return ducked ? 'Tocando, mais baixo enquanto a voz fala.' : 'Tocando.'
  if (status === 'blocked') return 'O navegador segurou o som. Toque em qualquer lugar da cena para soltar.'
  if (status === 'paused') return 'Pausada enquanto a aba está escondida.'
  if (status === 'error') return 'O navegador não conseguiu tocar essa música.'
  return 'Preparando…'
}

export default function SoundtrackControl({ campaignId, sceneTheme = '' }) {
  const panelId = useId()
  const [library, setLibrary] = useState(null)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const [prefs, setPrefs] = useState(() => loadPrefs(campaignId))
  const [file, setFile] = useState(null)
  const [fileNote, setFileNote] = useState('')
  const [open, setOpen] = useState(false)
  const [status, setStatus] = useState('idle')
  const [ducked, setDucked] = useState(() => voicesActive() > 0)
  const [audible, setAudible] = useState(false)
  const playerRef = useRef(null)
  const prefsRef = useRef(prefs)
  const fileRef = useRef(file)
  const rootRef = useRef(null)
  const buttonRef = useRef(null)
  const inputRef = useRef(null)
  const libraryRef = useRef(library)
  const sceneThemeRef = useRef(sceneTheme)
  const blobsRef = useRef(new Map())
  const playingKeyRef = useRef('')
  const requestRef = useRef(0)
  prefsRef.current = prefs
  fileRef.current = file
  libraryRef.current = library
  sceneThemeRef.current = sceneTheme

  const sourceFor = useCallback((nextPrefs, currentFile, lib = libraryRef.current) => chooseSource({
    prefs: nextPrefs, now: lib?.now, tracks: allTracks(lib), file: currentFile, sceneTheme: sceneThemeRef.current,
  }), [])

  const trackBlob = useCallback(async (trackId) => {
    const cache = blobsRef.current
    if (cache.has(trackId)) return cache.get(trackId)
    const blob = await fetchTrackFile(trackId)
    cache.set(trackId, blob)
    while (cache.size > BLOB_CACHE) cache.delete(cache.keys().next().value)
    return blob
  }, [])

  const player = useCallback(() => {
    if (!playerRef.current) {
      playerRef.current = createSoundtrackPlayer({ onState: (next) => setStatus(next) })
      playerRef.current.setDucked(voicesActive() > 0)
    }
    return playerRef.current
  }, [])

  // force: reinicia mesmo que a música seja a mesma (arquivo trocado).
  const startMusic = useCallback(async (next, currentFile, { force = false } = {}) => {
    const source = sourceFor(next, currentFile)
    const key = sourceKey(source)
    if (!force && key === playingKeyRef.current && playerRef.current
      && playerRef.current.state !== 'idle' && playerRef.current.state !== 'error') return
    const request = ++requestRef.current
    playingKeyRef.current = key
    if (!playerRef.current || playerRef.current.state === 'idle') setStatus('loading')
    try {
      const p = player()
      p.setVolume(next.volume)
      if (source.kind === 'track') {
        const blob = await trackBlob(source.id)
        if (request !== requestRef.current) return
        await p.playFile(blob)
      } else if (source.kind === 'file') await p.playFile(currentFile.blob)
      else await p.playTheme(source.id)
    } catch {
      if (request !== requestRef.current) return
      playingKeyRef.current = ''
      setStatus('error')
    }
  }, [player, sourceFor, trackBlob])

  const stopMusic = useCallback(() => {
    requestRef.current += 1
    playingKeyRef.current = ''
    playerRef.current?.stop()
  }, [])

  // Biblioteca do servidor e a faixa de agora. Falha em silêncio: sem ela o
  // controle segue com os temas embutidos e o arquivo do jogador.
  const reloadLibrary = useCallback(async () => {
    if (!campaignId) return null
    try {
      const next = await getSoundtrack('adventure', campaignId)
      setLibrary(next)
      libraryRef.current = next
      return next
    } catch {
      return null
    }
  }, [campaignId])

  // Troca de campanha: carrega preferência e arquivo dela; retoma se ligada.
  useEffect(() => {
    let alive = true
    const saved = loadPrefs(campaignId)
    const untouched = !hasPrefs(campaignId)
    setPrefs(saved)
    prefsRef.current = saved
    setFile(null)
    setFileNote('')
    setLibrary(null)
    libraryRef.current = null
    blobsRef.current.clear()
    stopMusic()
    setStatus('idle')
    Promise.all([loadFile(campaignId), reloadLibrary()]).then(([stored, lib]) => {
      if (!alive) return
      setFile(stored)
      fileRef.current = stored
      let next = saved
      // Campanha com faixas ou música do mundo, e o jogador ainda não mexeu:
      // já fica em "Automática" (continua em silêncio até ligar).
      if (untouched && (allTracks(lib).some((track) => track.use) || lib?.now?.theme)) {
        next = { ...saved, theme: AUTO_THEME }
        setPrefs(next)
        prefsRef.current = next
      }
      if (next.enabled) startMusic(next, stored)
    })
    return () => {
      alive = false
    }
  }, [campaignId, startMusic, stopMusic, reloadLibrary])

  // A cena mudou (turno, viagem, combate): relê a faixa de agora. O aviso de
  // música do próprio turno vale na hora, antes da releitura.
  useEffect(() => {
    if (!campaignId) return undefined
    let timer = null
    const refresh = () => {
      clearTimeout(timer)
      timer = setTimeout(() => {
        if (!document.hidden) reloadLibrary()
      }, LIVE_DEBOUNCE_MS)
    }
    const onLive = (event) => {
      const detail = event.detail || {}
      if (detail.adventureId && String(detail.adventureId) !== String(campaignId)) return
      const music = detail.data?.music || detail.data?.resolution?.music
      if (music && libraryRef.current) {
        const lib = libraryRef.current
        const next = { ...lib, now: applyTurnMusic(lib.now, music, allTracks(lib)) }
        libraryRef.current = next
        setLibrary(next)
      }
      refresh()
    }
    const interval = setInterval(() => {
      if (!document.hidden && prefsRef.current.enabled && prefsRef.current.theme === AUTO_THEME) reloadLibrary()
    }, REFRESH_MS)
    window.addEventListener('aidungeon-live', onLive)
    return () => {
      clearTimeout(timer)
      clearInterval(interval)
      window.removeEventListener('aidungeon-live', onLive)
    }
  }, [campaignId, reloadLibrary])

  // A música certa mudou sem o jogador mexer (cena nova, faixa apagada):
  // cruza para ela. A troca feita pelo jogador passa por `update`.
  const current = sourceFor(prefs, file, library)
  const currentKey = sourceKey(current)
  useEffect(() => {
    if (!prefsRef.current.enabled || !playingKeyRef.current) return
    if (currentKey !== playingKeyRef.current) startMusic(prefsRef.current, fileRef.current)
  }, [currentKey, sceneTheme, startMusic])

  // Sair da cena: o som para junto.
  useEffect(() => () => {
    playerRef.current?.dispose()
    playerRef.current = null
  }, [])

  // Narração ou fala de NPC: abaixa a música.
  useEffect(() => {
    const onVoice = (event) => {
      const active = Boolean(event.detail?.active)
      setDucked(active)
      playerRef.current?.setDucked(active)
    }
    window.addEventListener(VOICE_EVENT, onVoice)
    return () => window.removeEventListener(VOICE_EVENT, onVoice)
  }, [])

  // Aba escondida pausa; ao voltar, retoma se o jogador deixou ligada.
  useEffect(() => {
    const onVisibility = () => {
      const p = playerRef.current
      if (!p) return
      if (document.hidden) p.suspend()
      else if (prefsRef.current.enabled) p.resume()
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [])

  // Autoplay bloqueado: o próximo gesto do jogador solta o som.
  useEffect(() => {
    if (status !== 'blocked') return undefined
    const onGesture = () => playerRef.current?.resume()
    window.addEventListener('pointerdown', onGesture, true)
    window.addEventListener('keydown', onGesture, true)
    return () => {
      window.removeEventListener('pointerdown', onGesture, true)
      window.removeEventListener('keydown', onGesture, true)
    }
  }, [status])

  // Indicador "tem som de verdade": mede a saída enquanto toca.
  useEffect(() => {
    if (status !== 'playing') {
      setAudible(false)
      return undefined
    }
    const timer = setInterval(() => {
      setAudible((playerRef.current?.level() || 0) > AUDIBLE_RMS)
    }, 700)
    return () => clearInterval(timer)
  }, [status])

  // Painel: fecha com Escape (antes da cena, que fecharia tudo) e clique fora.
  useEffect(() => {
    if (!open) return undefined
    const onKey = (event) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      setOpen(false)
      buttonRef.current?.focus()
    }
    const onPointer = (event) => {
      if (!rootRef.current?.contains(event.target)) setOpen(false)
    }
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('pointerdown', onPointer, true)
    return () => {
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('pointerdown', onPointer, true)
    }
  }, [open])

  const update = (patch) => {
    const before = prefsRef.current
    const next = { ...before, ...patch }
    prefsRef.current = next
    setPrefs(next)
    savePrefs(campaignId, next)
    if (!next.enabled) {
      if (before.enabled) stopMusic()
      return
    }
    if (!before.enabled || next.theme !== before.theme) startMusic(next, fileRef.current)
    else if (status === 'blocked' || status === 'paused') playerRef.current?.resume()
    if (next.volume !== before.volume) playerRef.current?.setVolume(next.volume)
  }

  const onPickFile = async (event) => {
    const picked = event.target.files?.[0]
    event.target.value = ''
    if (!picked) return
    const problem = fileProblem(picked)
    if (problem) {
      setFileNote(problem)
      return
    }
    const stored = await saveFile(campaignId, picked)
    setFile(stored)
    fileRef.current = stored
    setFileNote(stored.persisted ? '' : 'O navegador não deixou guardar: vale só até fechar a cena.')
    const before = prefsRef.current
    update({ enabled: true, theme: FILE_THEME })
    // Já tocava um arquivo: update não reinicia, troca aqui.
    if (before.enabled && before.theme === FILE_THEME) startMusic(prefsRef.current, stored, { force: true })
  }

  const onDownload = async () => {
    try {
      if (current.kind === 'theme') {
        const wav = themeWav(current.id)
        saveBlob(new Blob([wav.bytes], { type: 'audio/wav' }), wav.name)
      } else if (current.kind === 'file') {
        saveBlob(file.blob, file.name)
      } else {
        const track = allTracks(library).find((row) => row.id === current.id)
        saveBlob(await trackBlob(current.id), `${fileSafe(current.title)}${TRACK_EXT[track?.mime] || ''}`)
      }
    } catch {
      setFileNote('Não foi possível baixar esta música.')
    }
  }

  const onLibraryChanged = async () => {
    blobsRef.current.clear()
    const lib = await reloadLibrary()
    const chosen = trackIdOf(prefsRef.current.theme)
    // A faixa escolhida foi apagada: volta para a automática.
    if (chosen && lib && !allTracks(lib).some((track) => track.id === chosen)) update({ theme: AUTO_THEME })
  }

  const onRemoveFile = async () => {
    await removeFile(campaignId)
    setFile(null)
    fileRef.current = null
    setFileNote('')
    if (prefsRef.current.theme === FILE_THEME) update({ theme: DEFAULT_THEME })
  }

  const playing = prefs.enabled && status === 'playing'
  const label = prefs.enabled ? (status === 'blocked' ? 'Trilha (bloqueada)' : 'Trilha ligada') : 'Trilha desligada'
  return (
    <div className="st-root" ref={rootRef}>
      <button
        ref={buttonRef}
        type="button"
        className={`vn-btn st-toggle${prefs.enabled ? ' is-on' : ''}${status === 'blocked' && prefs.enabled ? ' is-blocked' : ''}`}
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={`${label}. Abrir opções de música`}
        title={label}
        data-status={prefs.enabled ? status : 'off'}
        data-audible={audible ? 'true' : 'false'}
        onClick={() => setOpen((value) => !value)}
      >
        <Music size={15} aria-hidden="true" />
        <span className="st-toggle-text">Trilha</span>
        {playing && <span className={`st-dot${audible ? ' is-live' : ''}`} aria-hidden="true" />}
      </button>

      {open && (
        <div className="st-panel" id={panelId} role="group" aria-label="Trilha musical">
          <label className="st-row st-switch">
            <input
              type="checkbox"
              role="switch"
              checked={prefs.enabled}
              onChange={(event) => update({ enabled: event.target.checked })}
            />
            <span>Tocar trilha nesta campanha</span>
          </label>

          <label className="st-row st-stack">
            <span>Volume: {Math.round(prefs.volume * 100)}%</span>
            <input
              type="range"
              min="0"
              max="100"
              step="1"
              value={Math.round(prefs.volume * 100)}
              onChange={(event) => update({ volume: Number(event.target.value) / 100 })}
            />
          </label>

          <label className="st-row st-stack">
            <span>Música</span>
            <select value={prefs.theme} onChange={(event) => update({ theme: event.target.value })}>
              <option value={AUTO_THEME}>Automática — segue a cena</option>
              {THEMES.map((theme) => (
                <option key={theme.id} value={theme.id}>{theme.title} — {theme.mood}</option>
              ))}
              {allTracks(library).map((track) => (
                <option key={track.id} value={trackTheme(track.id)}>Faixa: {track.name}</option>
              ))}
              {file && <option value={FILE_THEME}>Meu arquivo: {file.name}</option>}
            </select>
            <span className="st-note" aria-live="polite">
              {prefs.theme === AUTO_THEME ? 'Agora: ' : ''}{sourceLine(current, { auto: prefs.theme === AUTO_THEME })}
            </span>
          </label>

          <div className="st-file-actions">
            <button type="button" className="vn-btn" onClick={() => { setOpen(false); setLibraryOpen(true) }}>
              <ListMusic size={14} aria-hidden="true" /> Faixas da campanha
            </button>
            <button type="button" className="vn-btn" onClick={onDownload}>
              <Download size={14} aria-hidden="true" /> Baixar
            </button>
          </div>

          <div className="st-row st-stack st-file">
            <input
              ref={inputRef}
              type="file"
              accept="audio/*,.mp3,.ogg,.oga,.opus,.wav,.m4a,.aac,.flac,.webm"
              className="st-file-input"
              tabIndex={-1}
              aria-hidden="true"
              onChange={onPickFile}
            />
            <div className="st-file-actions">
              <button type="button" className="vn-btn" onClick={() => inputRef.current?.click()}>
                <Upload size={14} aria-hidden="true" /> {file ? 'Trocar arquivo' : 'Usar arquivo meu'}
              </button>
              {file && (
                <button type="button" className="vn-btn" onClick={onRemoveFile} aria-label={`Remover ${file.name}`}>
                  <Trash2 size={14} aria-hidden="true" /> Remover
                </button>
              )}
            </div>
            {file && <p className="st-note">{file.name} · {formatBytes(file.size)}</p>}
            <p className="st-note">
              Arquivo seu fica só neste navegador: não entra no save, no pacote .aidl.zip nem toca para os outros jogadores.
            </p>
            {fileNote && <p className="st-note st-warn" role="alert">{fileNote}</p>}
          </div>

          <p className="st-note st-status" aria-live="polite">{statusText(status, { ducked, enabled: prefs.enabled })}</p>
          <p className="st-note">Abaixa sozinha quando a narração ou um personagem fala. Temas compostos aqui, sem internet.</p>
        </div>
      )}

      {libraryOpen && createPortal(
        <Modal
          title="Trilha desta campanha"
          icon={Music}
          onClose={() => setLibraryOpen(false)}
          wide
          minimizable={false}
          footer={<button type="button" onClick={() => setLibraryOpen(false)} className={btnSecondary}>Fechar</button>}
        >
          <SoundtrackLibrary scope="adventure" id={campaignId} onChanged={onLibraryChanged} />
        </Modal>,
        document.body,
      )}
    </div>
  )
}
