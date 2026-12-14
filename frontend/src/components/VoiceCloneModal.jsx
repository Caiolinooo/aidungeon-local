import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Mic, Square, Upload } from 'lucide-react'
import { api } from '../api.js'
import Modal from './Modal.jsx'
import { EmptyState, Field, btnPrimary, btnSecondary, inputCls, labelCls } from './modalUi.jsx'
import { REFERENCE_MAX_S, shortenReference } from '../voiceReference.js'

// O servidor recusa acima de 30 s; o gravador para antes para sobrar folga.
const RECORD_MAX_S = 25
const IDEAL_MIN_S = 5
const IDEAL_MAX_S = REFERENCE_MAX_S
// Frase para ler em voz alta: uns 10 s, sons variados e pontuação com pausa.
const SCRIPT = 'Numa manhã fria, o velho barqueiro chamou: "Quem quer atravessar o rio agora?" '
  + 'Ninguém respondeu, mas eu peguei a mochila, sorri e subi no barco.'
const SAMPLE_LINE = 'Olá. Esta é a minha voz, pronta para a próxima aventura.'

function messageFor(error) {
  const code = error && error.code
  if (code === 'voice_name_taken') return 'Você já tem uma voz com esse nome.'
  if (code === 'audio_too_short') return 'O áudio precisa ter pelo menos 3 segundos de fala.'
  if (code === 'audio_too_long') return 'O áudio pode ter no máximo 30 segundos de fala.'
  if (code === 'ref_text_empty') return 'Digite o que foi dito nesse áudio.'
  if (code === 'invalid_audio') return 'Não foi possível ler esse áudio.'
  return (error && error.message) || 'Falha ao clonar a voz.'
}

function recordingName(type) {
  if (type.includes('mp4') || type.includes('m4a')) return 'gravacao.m4a'
  if (type.includes('ogg')) return 'gravacao.ogg'
  return 'gravacao.webm'
}

function durationHint(seconds) {
  if (!seconds) return ''
  if (seconds < IDEAL_MIN_S) return `Curto: o ideal é de ${IDEAL_MIN_S} a ${IDEAL_MAX_S} segundos.`
  if (seconds > IDEAL_MAX_S + 5) return `Longo: o ideal é de ${IDEAL_MIN_S} a ${IDEAL_MAX_S} segundos.`
  return ''
}

// Botões de texto com área de toque de 40 px no celular.
const linkBtn = 'min-h-10 rounded-lg px-2 text-sm underline underline-offset-2 hover:text-primary disabled:opacity-40 sm:min-h-9'

export default function VoiceCloneModal({ open, onClose, onDeleted, assign }) {
  const [name, setName] = useState(() => (
    assign.kind === 'card' && assign.cardName && assign.cardName !== 'Personagem' ? assign.cardName.slice(0, 40) : ''
  ))
  const [refText, setRefText] = useState('')
  const [audioFile, setAudioFile] = useState(null)
  const [audioUrl, setAudioUrl] = useState('')
  const [duration, setDuration] = useState(0)
  const [trimmedFrom, setTrimmedFrom] = useState(0)
  const [recording, setRecording] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const [busy, setBusy] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [error, setError] = useState('')
  const [cloned, setCloned] = useState([])
  const [confirmId, setConfirmId] = useState('')
  const [playingId, setPlayingId] = useState('')
  const recRef = useRef(null)
  const streamRef = useRef(null)
  const chunksRef = useRef([])
  const timerRef = useRef(null)
  const urlRef = useRef('')
  const requestsRef = useRef(null)
  const activeRef = useRef(false)
  const sessionRef = useRef(0)
  const busyRef = useRef(false)
  // O texto ainda é o da transcrição (ou vazio): uma nova transcrição pode trocá-lo.
  const autoTextRef = useRef(true)
  const sampleRef = useRef(null)
  busyRef.current = busy

  // Salvando, a janela não fecha por Esc, ✕ nem clique fora.
  const requestClose = () => {
    if (!busyRef.current) close(null)
  }

  function stopSample() {
    const sample = sampleRef.current
    sampleRef.current = null
    if (sample) {
      sample.audio.onended = null
      sample.audio.pause()
      URL.revokeObjectURL(sample.url)
    }
    setPlayingId('')
  }

  function cleanup() {
    activeRef.current = false
    sessionRef.current += 1
    const controller = requestsRef.current
    requestsRef.current = null
    controller?.abort()
    clearInterval(timerRef.current)
    stopSample()

    const rec = recRef.current
    recRef.current = null
    if (rec) {
      rec.ondataavailable = null
      rec.onstop = null
      if (rec.state !== 'inactive') {
        try { rec.stop() } catch { /* recorder já parou */ }
      }
    }
    const stream = streamRef.current || rec?.stream
    streamRef.current = null
    stream?.getTracks().forEach((track) => track.stop())

    if (urlRef.current) {
      URL.revokeObjectURL(urlRef.current)
      urlRef.current = ''
    }
  }

  function close(result) {
    cleanup()
    onClose(result)
  }

  function isCurrent(controller, session) {
    return activeRef.current
      && sessionRef.current === session
      && !controller.signal.aborted
  }

  useEffect(() => {
    if (!open) return undefined
    activeRef.current = true
    sessionRef.current += 1
    setBusy(false)
    setRecording(false)
    const controller = new AbortController()
    requestsRef.current = controller
    let cancelled = false
    api.voice.list({ signal: controller.signal })
      .then((data) => { if (!cancelled && !controller.signal.aborted) setCloned(data.cloned || []) })
      .catch(() => { if (!cancelled && !controller.signal.aborted) setCloned([]) })
    return () => {
      cancelled = true
      cleanup()
    }
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!open) return null

  const target = assign.kind === 'narrator'
    ? 'Narrador'
    : `Personagem: ${assign.cardName || 'Personagem'}`

  async function setAudio(original, knownSeconds = 0) {
    const session = sessionRef.current
    // Referência longa deixa a voz lenta demais para narrar: corta numa pausa
    // antes de transcrever, para o texto continuar igual ao áudio.
    const { file, seconds: cutSeconds, trimmedFrom: longFrom } = await shortenReference(original)
    if (!activeRef.current || sessionRef.current !== session) return
    if (urlRef.current) URL.revokeObjectURL(urlRef.current)
    const url = URL.createObjectURL(file)
    urlRef.current = url
    setAudioFile(file)
    setAudioUrl(url)
    setDuration(cutSeconds || knownSeconds)
    setTrimmedFrom(longFrom)
    transcribe(file, false)
  }

  async function transcribe(file, force) {
    const controller = requestsRef.current
    const session = sessionRef.current
    if (!controller) return
    setError('')
    setTranscribing(true)
    try {
      const { text } = await api.voice.stt(file, { signal: controller.signal })
      if (!isCurrent(controller, session)) return
      if (text && text.trim() && (force || autoTextRef.current)) {
        setRefText(text.trim())
        autoTextRef.current = true
      }
    } catch (err) {
      if (isCurrent(controller, session)) setError(messageFor(err))
    } finally {
      if (isCurrent(controller, session)) setTranscribing(false)
    }
  }

  async function startRec() {
    const session = sessionRef.current
    setError('')
    let stream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      if (activeRef.current && sessionRef.current === session) {
        setError('Não foi possível acessar o microfone.')
      }
      return
    }
    if (!activeRef.current || sessionRef.current !== session) {
      stream.getTracks().forEach((track) => track.stop())
      return
    }
    streamRef.current = stream
    const rec = new MediaRecorder(stream)
    const startedAt = Date.now()
    chunksRef.current = []
    rec.ondataavailable = (event) => {
      if (sessionRef.current === session && event.data && event.data.size) {
        chunksRef.current.push(event.data)
      }
    }
    rec.onstop = () => {
      stream.getTracks().forEach((track) => track.stop())
      if (streamRef.current === stream) streamRef.current = null
      if (recRef.current === rec) recRef.current = null
      if (!activeRef.current || sessionRef.current !== session) return
      const type = rec.mimeType || 'audio/webm'
      const blob = new Blob(chunksRef.current, { type })
      // A gravação do Chrome não diz a duração ao <audio>: vale o relógio.
      setAudio(new File([blob], recordingName(type), { type }), (Date.now() - startedAt) / 1000)
    }
    rec.start()
    recRef.current = rec
    setRecording(true)
    setSeconds(0)
    clearInterval(timerRef.current)
    timerRef.current = setInterval(() => {
      const elapsed = Math.floor((Date.now() - startedAt) / 1000)
      setSeconds(elapsed)
      if (elapsed >= RECORD_MAX_S) stopRec()
    }, 250)
  }

  function stopRec() {
    clearInterval(timerRef.current)
    const rec = recRef.current
    if (rec && rec.state !== 'inactive') rec.stop()
    setRecording(false)
  }

  async function applyVoice(voice) {
    const controller = requestsRef.current
    const session = sessionRef.current
    if (!controller) return
    setBusy(true)
    setError('')
    try {
      if (assign.kind === 'narrator') {
        await api.voice.putSettings({ narrator_voice: voice.id }, { signal: controller.signal })
      } else {
        await api.updateCard(assign.adventureId, assign.cardId, { voice: voice.id }, { signal: controller.signal })
      }
      if (isCurrent(controller, session)) close(voice)
    } catch (err) {
      if (!isCurrent(controller, session)) return
      setError(messageFor(err))
      setBusy(false)
    }
  }

  async function save() {
    const controller = requestsRef.current
    const session = sessionRef.current
    if (!controller) return
    setBusy(true)
    setError('')
    try {
      const saved = await api.voice.clone(audioFile, name.trim(), refText.trim(), { signal: controller.signal })
      if (!isCurrent(controller, session)) return
      setCloned((list) => (list.some((item) => item.id === saved.id) ? list : [...list, { id: saved.id, name: saved.name }]))
      await applyVoice(saved)
    } catch (err) {
      if (!isCurrent(controller, session)) return
      setError(messageFor(err))
      setBusy(false)
    }
  }

  async function remove(id) {
    const controller = requestsRef.current
    const session = sessionRef.current
    if (!controller) return
    setConfirmId('')
    setBusy(true)
    setError('')
    try {
      await api.voice.remove(id, { signal: controller.signal })
      if (!isCurrent(controller, session)) return
      if (playingId === id) stopSample()
      setCloned((list) => list.filter((item) => item.id !== id))
      onDeleted?.(id)
    } catch (err) {
      if (isCurrent(controller, session)) setError(messageFor(err))
    } finally {
      if (isCurrent(controller, session)) setBusy(false)
    }
  }

  async function listen(item) {
    const controller = requestsRef.current
    const session = sessionRef.current
    if (!controller) return
    stopSample()
    setPlayingId(item.id)
    setError('')
    try {
      const blob = await api.voice.tts(SAMPLE_LINE, item.id, {
        adventureId: assign.adventureId,
        signal: controller.signal,
      })
      if (!isCurrent(controller, session)) return
      const url = URL.createObjectURL(blob)
      const audio = new Audio(url)
      sampleRef.current = { audio, url }
      audio.onended = () => {
        if (sampleRef.current?.audio === audio) stopSample()
      }
      await audio.play()
    } catch (err) {
      if (!isCurrent(controller, session)) return
      stopSample()
      setError(messageFor(err))
    }
  }

  const canSave = !busy && !recording && name.trim() && refText.trim() && audioFile
  const hint = durationHint(duration)

  const pickBtn = `${btnSecondary} cursor-pointer`
  return createPortal(
    <Modal
      title="Clonar voz"
      subtitle={target}
      icon={Mic}
      onClose={requestClose}
      minimizable={false}
      layer="raised"
      footer={(
        <>
          <button type="button" disabled={busy} onClick={() => close(null)} className={btnSecondary}>
            Cancelar
          </button>
          <button type="button" disabled={!canSave} onClick={save} className={btnPrimary}>
            {busy ? 'Salvando…' : 'Salvar e usar'}
          </button>
        </>
      )}
    >
      <div className="flex flex-col gap-4 text-secondary">
        <Field label="Nome">
          <input
            value={name}
            maxLength={40}
            onChange={(event) => setName(event.target.value)}
            className={inputCls}
          />
        </Field>

        <div>
          <div className={`${labelCls} mb-1.5`}>Áudio de referência</div>
          <div className="rounded-lg border border-subtle bg-surface/60 p-3 text-xs text-muted">
            <p>
              Grave de {IDEAL_MIN_S} a {IDEAL_MAX_S} segundos num lugar quieto, só uma pessoa falando, no tom em que a voz deve narrar.
              Se não souber o que dizer, leia:
            </p>
            <p className="mt-2 text-sm italic text-secondary">{SCRIPT}</p>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <label className={pickBtn}>
              <Upload className="h-4 w-4" aria-hidden="true" />
              Enviar áudio
              <input
                type="file"
                accept="audio/*"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files && event.target.files[0]
                  event.target.value = ''
                  if (file) setAudio(file)
                }}
              />
            </label>
            {recording ? (
              <button type="button" onClick={stopRec} className={`${btnSecondary} border-red-700/70 text-red-300`}>
                <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                Parar ({seconds}s de {RECORD_MAX_S}s)
              </button>
            ) : (
              <button type="button" onClick={startRec} disabled={busy} className={btnSecondary}>
                <Mic className="h-4 w-4" aria-hidden="true" />
                Gravar
              </button>
            )}
          </div>

          {audioUrl && (
            <>
              <audio
                className="mt-3 w-full"
                controls
                src={audioUrl}
                onLoadedMetadata={(event) => {
                  const value = event.currentTarget.duration
                  if (Number.isFinite(value) && value > 0) setDuration(value)
                }}
              />
              {duration > 0 && (
                <p className={`mt-1 text-xs ${hint ? 'text-amber-400' : 'text-muted'}`}>
                  {Math.round(duration)} s{hint ? ` · ${hint}` : ''}
                </p>
              )}
              {trimmedFrom > 0 && (
                <p className="mt-1 text-xs text-muted">
                  Usei os primeiros {Math.round(duration)} s dos {Math.round(trimmedFrom)} s: com referência curta a voz fala rápido o bastante para narrar ao vivo.
                </p>
              )}
            </>
          )}
        </div>

        <Field
          label="O que foi dito"
          as="div"
          action={(
            <button
              type="button"
              disabled={!audioFile || busy || transcribing}
              onClick={() => audioFile && transcribe(audioFile, true)}
              className="min-h-9 text-xs text-muted underline underline-offset-2 hover:text-primary disabled:opacity-40"
            >
              {transcribing ? 'Transcrevendo…' : 'Transcrever de novo'}
            </button>
          )}
        >
          <textarea
            aria-label="O que foi dito"
            value={refText}
            rows={3}
            onChange={(event) => {
              autoTextRef.current = false
              setRefText(event.target.value)
            }}
            placeholder={transcribing ? 'Transcrevendo…' : 'O texto exato do áudio. Ele é preenchido sozinho depois de gravar.'}
            className={`${inputCls} resize-y`}
          />
        </Field>

        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}

        <div className="border-t border-subtle pt-4">
          <h3 className={`${labelCls} mb-2`}>Vozes salvas</h3>
          {cloned.length === 0 && (
            <EmptyState icon={Mic} title="Nenhuma voz clonada ainda">A voz que você salvar aparece aqui.</EmptyState>
          )}
          <ul className="flex flex-col divide-y divide-subtle">
            {cloned.map((item) => (
              <li key={item.id} className="flex flex-wrap items-center justify-between gap-x-2 py-0.5 text-sm">
                <span className="min-w-0 truncate text-primary">{item.name}</span>
                {confirmId === item.id ? (
                  <span className="flex items-center gap-1">
                    <span className="text-xs text-muted">Apagar de vez?</span>
                    <button type="button" disabled={busy} onClick={() => remove(item.id)} className={`${linkBtn} text-red-400`}>
                      Apagar
                    </button>
                    <button type="button" disabled={busy} onClick={() => setConfirmId('')} className={linkBtn}>
                      Manter
                    </button>
                  </span>
                ) : (
                  <span className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={busy || playingId === item.id}
                      onClick={() => listen(item)}
                      className={linkBtn}
                    >
                      {playingId === item.id ? 'Tocando…' : 'Ouvir'}
                    </button>
                    <button type="button" disabled={busy} onClick={() => applyVoice(item)} className={linkBtn}>
                      Usar
                    </button>
                    <button type="button" disabled={busy} onClick={() => setConfirmId(item.id)} className={`${linkBtn} ml-2`}>
                      Apagar
                    </button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Modal>,
    document.body,
  )
}
