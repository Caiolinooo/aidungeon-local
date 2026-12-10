// Botão "Trilha" da cena: liga/desliga, volume, tema offline e arquivo do
// jogador. Preferência por campanha, só neste navegador. Silêncio até o
// jogador ligar; para ao sair da cena; abaixa quando uma voz fala.

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Music, Trash2, Upload } from 'lucide-react'
import { VOICE_EVENT, voicesActive } from '../../pcmStream.js'
import { DEFAULT_THEME, THEMES, themeById } from './soundtrackMusic.js'
import { createSoundtrackPlayer } from './soundtrackPlayer.js'
import {
  FILE_THEME,
  fileProblem,
  formatBytes,
  loadFile,
  loadPrefs,
  removeFile,
  saveFile,
  savePrefs,
} from './soundtrackStore.js'
import './SoundtrackControl.css'

const AUDIBLE_RMS = 0.002

export function statusText(status, { ducked = false, enabled = false } = {}) {
  if (!enabled) return 'Desligada. Nada toca até você ligar.'
  if (status === 'playing') return ducked ? 'Tocando, mais baixo enquanto a voz fala.' : 'Tocando.'
  if (status === 'blocked') return 'O navegador segurou o som. Toque em qualquer lugar da cena para soltar.'
  if (status === 'paused') return 'Pausada enquanto a aba está escondida.'
  if (status === 'error') return 'O navegador não conseguiu tocar essa música.'
  return 'Preparando…'
}

export default function SoundtrackControl({ campaignId }) {
  const panelId = useId()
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
  prefsRef.current = prefs
  fileRef.current = file

  const player = useCallback(() => {
    if (!playerRef.current) {
      playerRef.current = createSoundtrackPlayer({ onState: (next) => setStatus(next) })
      playerRef.current.setDucked(voicesActive() > 0)
    }
    return playerRef.current
  }, [])

  const startMusic = useCallback(async (next, currentFile) => {
    setStatus('loading')
    try {
      const p = player()
      p.setVolume(next.volume)
      if (next.theme === FILE_THEME && currentFile?.blob) await p.playFile(currentFile.blob)
      else await p.playTheme(themeById(next.theme) ? next.theme : DEFAULT_THEME)
    } catch {
      setStatus('error')
    }
  }, [player])

  // Troca de campanha: carrega preferência e arquivo dela; retoma se ligada.
  useEffect(() => {
    let alive = true
    const saved = loadPrefs(campaignId)
    setPrefs(saved)
    setFile(null)
    setFileNote('')
    playerRef.current?.stop()
    setStatus('idle')
    loadFile(campaignId).then((stored) => {
      if (!alive) return
      setFile(stored)
      if (saved.enabled) startMusic(saved, stored)
    })
    return () => {
      alive = false
    }
  }, [campaignId, startMusic])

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
      if (before.enabled) playerRef.current?.stop()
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
    if (before.enabled && before.theme === FILE_THEME) startMusic(prefsRef.current, stored)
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
              {THEMES.map((theme) => (
                <option key={theme.id} value={theme.id}>{theme.title} — {theme.mood}</option>
              ))}
              {file && <option value={FILE_THEME}>Meu arquivo: {file.name}</option>}
            </select>
          </label>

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
    </div>
  )
}
