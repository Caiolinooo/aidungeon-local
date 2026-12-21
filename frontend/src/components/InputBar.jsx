import { useEffect, useRef, useState } from 'react'
import { ArrowUp, Dices, Globe, LoaderCircle, Mic, Sparkles, Square, X } from 'lucide-react'
import { startLiveDictation } from '../liveDictation.js'
import { api } from '../api.js'
import { useToast } from './Toast.jsx'
import { loadDraft, saveDraft } from './sceneTalk.js'
import UsableChips from './UsableChips.jsx'

const TABS = [
  { id: 'do', label: 'Ação', placeholder: 'O que você faz?' },
  { id: 'say', label: 'Fala', placeholder: 'O que você diz?' },
  { id: 'story', label: 'História', placeholder: 'O que acontece em seguida?' },
]

// Mime da gravação. 'audio/webm' pelado faz o Chrome lançar NotSupportedError
// em alguns builds mesmo com isTypeSupported true — por isso a ordem tenta
// opus explícito e, se o construtor falhar, o default do browser.
function preferredMicMime() {
  if (typeof MediaRecorder === 'undefined' || !MediaRecorder.isTypeSupported) return ''
  for (const mime of ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']) {
    if (MediaRecorder.isTypeSupported(mime)) return mime
  }
  return ''
}

// Barra de entrada fixa no rodapé: tabs [Do | Say | Story], textarea
// (Enter envia, Shift+Enter quebra linha) e botão Send.
// Desabilitada durante a geração (backend também responde 409).
// onTextChange(text) (opcional): avisa o pai quando o usuário digita/limpa —
// usado pelo Play p/ esconder as "choices" enquanto há texto no input.
// v0.4.0: botão 🎙 dita o texto (MediaRecorder → POST /api/stt) e ANEXA a
// transcrição ao conteúdo atual do input.
// v0.7.0: `tabs` dinâmicas do ui_profile da IA (labels/placeholders por
// gênero; ids continuam do/say/story), botão 🎲 abre o GamePanel quando há
// widgets, e `inject` ({text, nonce, type?}) anexa texto vindo dos widgets.
// Sugestões e atalhos "Uso <item>" também entram por aqui (com `type`, que
// escolhe a aba): o jogador revisa e envia. `onIdeas` pede sugestões na hora;
// `usablesFor` (id da aventura) liga a fileira de itens e poderes.
const DEFAULT_TABS = TABS

export default function InputBar({
  disabled, disabledTurn = false, onSend, onTextChange,
  tabs = DEFAULT_TABS, inject = null, storyActions = [],
  panelAvailable = false, panelOpen = false, onTogglePanel, draftKey = '',
  onIdeas = null, ideasBusy = false, usablesFor = '', usablesKey = 0,
}) {
  const toast = useToast()
  const normTabs = (tabs && tabs.length ? tabs : DEFAULT_TABS).map((t) => ({
    ...t,
    id: t.id || t.type || 'do',
  }))
  const [tab, setTab] = useState(normTabs[0]?.id ?? 'do')
  // draftKey (id da aventura): o rascunho sobrevive a recarregar, ao replay
  // e a fechar a aba; some quando a ação é enviada.
  const [text, setText] = useState(() => loadDraft(draftKey))
  const [recording, setRecording] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [micHint, setMicHint] = useState('')
  const [webOn, setWebOn] = useState(false)
  const areaRef = useRef(null)
  const recorderRef = useRef(null)
  const chunksRef = useRef([])
  const transcriptionControllerRef = useRef(null)
  const transcriptionTokenRef = useRef(0)
  // Desliga o texto parcial e a parada no silêncio da gravação em curso.
  const stopLiveRef = useRef(null)

  const active = normTabs.find((t) => t.id === tab) ?? normTabs[0] ?? DEFAULT_TABS[0]

  const draftKeyRef = useRef(draftKey)
  useEffect(() => {
    if (draftKeyRef.current !== draftKey) {
      draftKeyRef.current = draftKey
      const restored = loadDraft(draftKey)
      setText(restored)
      onTextChange?.(restored)
      return
    }
    saveDraft(draftKey, text)
  }, [draftKey, text, onTextChange])
  useEffect(() => {
    if (text) onTextChange?.(text)
    // só no primeiro render: avisa o Play do rascunho restaurado
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Tabs dinâmicas: se a tab atual sumiu do manifesto, volta p/ a primeira.
  useEffect(() => {
    if (!normTabs.some((t) => t.id === tab)) setTab(normTabs[0]?.id ?? 'do')
  }, [normTabs, tab])

  // Texto injetado pelos widgets do GamePanel (dado, "use item"…): ANEXA,
  // nunca sobrescreve o que o jogador já digitou. nonce = nova injeção.
  const lastInjectNonce = useRef(null)
  const insertText = (raw, type) => {
    const t = (raw || '').trim()
    if (!t) return
    if (type && normTabs.some((item) => item.id === type)) setTab(type)
    setText((prev) => {
      const next = prev.trim() ? `${prev.trimEnd()} ${t}` : t
      onTextChange?.(next)
      return next
    })
    areaRef.current?.focus()
  }
  const insertTextRef = useRef(insertText)
  insertTextRef.current = insertText
  useEffect(() => {
    if (!inject || inject.nonce === lastInjectNonce.current) return
    lastInjectNonce.current = inject.nonce
    insertTextRef.current(inject.text, inject.type)
  }, [inject])

  const inputLocked = disabled || disabledTurn

  const submitting = useRef(false)
  const currentText = useRef(text)
  currentText.current = text
  const submit = async () => {
    const t = text.trim()
    if (!t || inputLocked || submitting.current) return
    submitting.current = true
    try {
      const accepted = await onSend(tab, t, { webSearch: webOn, fromComposer: true })
      if (accepted && currentText.current === text && draftKeyRef.current === draftKey) {
        setText('')
        onTextChange?.('')
      }
    } finally {
      submitting.current = false
    }
  }

  // Para a gravação, cancela a transcrição e limpa stream/recorder no unmount.
  useEffect(() => {
    return () => {
      stopLiveRef.current?.()
      transcriptionTokenRef.current += 1
      transcriptionControllerRef.current?.abort()
      if (recorderRef.current) {
        recorderRef.current.onstop = null
        if (recorderRef.current.state !== 'inactive') recorderRef.current.stop()
        recorderRef.current.stream?.getTracks().forEach((t) => t.stop())
      }
    }
  }, [])

  const stopRecording = () => {
    // onstop do MediaRecorder faz o envio (o último chunk chega antes dele)
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop()
    }
  }

  const cancelTranscription = () => {
    transcriptionTokenRef.current += 1
    transcriptionControllerRef.current?.abort()
    transcriptionControllerRef.current = null
    setTranscribing(false)
    setMicHint('Transcrição cancelada.')
  }

  const startRecording = async () => {
    setMicHint('')
    // getUserMedia só existe em contexto seguro (https ou localhost).
    // http://host:2122 não pede permissão — a gravação morre aqui e o
    // /api/stt nunca é chamado.
    if (!window.isSecureContext) {
      const msg = 'O microfone precisa de HTTPS. Abra o jogo com https://, não com http://…:2122.'
      setMicHint(msg)
      toast(msg)
      return
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      const msg = 'Este navegador não grava áudio.'
      setMicHint(msg)
      toast(msg)
      return
    }
    let stream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (err) {
      const msg = err?.name === 'NotFoundError'
        ? 'Nenhum microfone encontrado neste aparelho.'
        : 'Acesso ao microfone negado — permita o microfone neste site e tente de novo.'
      setMicHint(msg)
      toast(msg)
      return
    }
    const mime = preferredMicMime()
    let rec
    try {
      rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
    } catch {
      try {
        rec = new MediaRecorder(stream)
      } catch (err) {
        stream.getTracks().forEach((t) => t.stop())
        const msg = err?.message || 'Não foi possível iniciar a gravação.'
        setMicHint(msg)
        toast(msg)
        return
      }
    }
    recorderRef.current = rec
    chunksRef.current = []
    rec.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) chunksRef.current.push(e.data)
    }
    rec.onstop = async () => {
      stopLiveRef.current?.()
      stopLiveRef.current = null
      stream.getTracks().forEach((t) => t.stop()) // solta o mic (some o indicador do SO)
      recorderRef.current = null
      setRecording(false)
      const blob = new Blob(chunksRef.current, { type: rec.mimeType || mime || 'audio/webm' })
      chunksRef.current = []
      if (blob.size < 200) {
        const msg = 'A gravação ficou vazia. Fale e toque no microfone de novo para parar.'
        setMicHint(msg)
        toast(msg)
        return
      }
      setMicHint('Transcrevendo… toque em ✕ para cancelar.')
      setTranscribing(true)
      const token = ++transcriptionTokenRef.current
      const controller = new AbortController()
      transcriptionControllerRef.current = controller
      try {
        const { text: spoken } = await api.voice.stt(blob, { signal: controller.signal })
        if (controller.signal.aborted || transcriptionTokenRef.current !== token) return
        const t = (spoken || '').trim()
        if (t) {
          setMicHint('')
          setText((prev) => {
            const next = prev.trim() ? `${prev.trimEnd()} ${t}` : t
            onTextChange?.(next)
            return next
          })
        } else {
          const msg = 'Nada foi reconhecido — fale mais perto do microfone.'
          setMicHint(msg)
          toast(msg)
        }
      } catch (e) {
        if (controller.signal.aborted || transcriptionTokenRef.current !== token) return
        setMicHint(e.message)
        toast(e.message)
      } finally {
        if (transcriptionTokenRef.current === token) {
          transcriptionControllerRef.current = null
          setTranscribing(false)
        }
      }
    }
    try {
      // timeslice: sem ele alguns browsers só entregam o áudio no stop e
      // o blob sai vazio se o clique de parar chega cedo demais.
      rec.start(250)
    } catch (err) {
      stream.getTracks().forEach((t) => t.stop())
      recorderRef.current = null
      const msg = err?.message || 'Não foi possível iniciar a gravação.'
      setMicHint(msg)
      toast(msg)
      return
    }
    setRecording(true)
    setMicHint('Ouvindo… pode falar. Para sozinho quando você fizer uma pausa.')
    // Texto parcial enquanto fala; uma pausa depois da fala encerra e transcreve.
    stopLiveRef.current = startLiveDictation({
      stream,
      getChunks: () => chunksRef.current,
      mimeType: rec.mimeType || mime,
      onPartial: (partial) => {
        if (recorderRef.current === rec) setMicHint(`Ouvindo: ${partial}`)
      },
      onSilence: () => {
        if (recorderRef.current === rec && rec.state !== 'inactive') rec.stop()
      },
    })
  }

  // O campo cresce a partir de uma linha até o limite da tela.
  useEffect(() => {
    const el = areaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 240)}px`
  }, [text])

  return (
    <div className="w-full shrink-0 border-t border-subtle bg-surface/95 px-3 pb-[max(0.375rem,env(safe-area-inset-bottom))] pt-1.5 backdrop-blur">
      <div className="mx-auto w-full max-w-4xl 2xl:max-w-5xl">
        {storyActions.length > 0 && (
          <div className="mb-2 flex items-center gap-1.5 overflow-x-auto pb-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <span className="shrink-0 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted">
              Na cena
            </span>
            {storyActions.map((action) => (
              <button
                key={`${action.type}-${action.text}`}
                type="button"
                onClick={() => onSend(action.type, action.text)}
                disabled={inputLocked}
                title={action.text}
                className="min-h-11 max-w-[18rem] shrink-0 truncate rounded-full border border-accent-pri/35 bg-accent-pri/10 px-3 py-1 text-left text-xs text-accent-pri hover:bg-accent-pri/20 disabled:cursor-not-allowed disabled:opacity-40 transition"
              >
                {action.label}
              </button>
            ))}
          </div>
        )}
        {usablesFor && (
          <UsableChips
            adventureId={usablesFor}
            refreshKey={usablesKey}
            disabled={inputLocked}
            onPick={(chip) => insertText(chip.text, 'do')}
          />
        )}
        {/* Uma caixa só: texto em cima; modo e botões na linha de baixo. */}
        <div className={`w-full rounded-2xl border bg-elevated transition-colors focus-within:border-accent-pri ${
          webOn ? 'border-accent-pri/50' : 'border-subtle'
        }`}>
          <textarea
            ref={areaRef}
            data-composer="true"
            value={text}
            onChange={(e) => {
              setText(e.target.value)
              onTextChange?.(e.target.value)
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault() // Enter envia; Shift+Enter quebra linha
                submit()
              }
            }}
            disabled={inputLocked}
            rows={1}
            placeholder={disabled ? 'A IA está escrevendo…' : active.placeholder}
            aria-label={active.label || 'Ação da história'}
            enterKeyHint="send"
            className="block max-h-[min(18dvh,15rem)] min-w-0 w-full resize-none rounded-t-2xl bg-transparent px-3 py-1.5 font-prose text-[15px] leading-relaxed text-primary outline-none placeholder:text-muted disabled:opacity-60"
          />
          <div className="flex min-w-0 items-center gap-1 px-1.5 pb-1.5 max-[380px]:gap-0 max-[380px]:px-0.5 max-[380px]:[&>button]:w-9 max-[380px]:[&>button]:min-w-9">
            <div
              className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
              role="tablist"
              aria-label="Tipo de entrada"
            >
              {normTabs.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={tab === t.id}
                  onClick={() => setTab(t.id)}
                  disabled={inputLocked}
                  title={t.placeholder || t.label}
                  className={`min-h-11 shrink-0 whitespace-nowrap rounded-full px-1.5 text-xs font-semibold transition-colors sm:min-h-9 sm:px-3 ${
                    tab === t.id
                      ? 'bg-accent-pri/15 text-accent-pri'
                      : 'text-muted hover:bg-surface hover:text-primary'
                  } disabled:opacity-50`}
                >
                  {t.label}
                </button>
              ))}
            </div>
            {panelAvailable && (
              <button
                type="button"
                onClick={onTogglePanel}
                disabled={inputLocked}
                title={panelOpen ? 'Esconder controles' : 'Mostrar controles (dados, atributos, inventário…)'}
                aria-label="Alternar controles do jogo"
                aria-pressed={panelOpen}
                className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-40 sm:h-9 sm:w-9 ${
                  panelOpen ? 'bg-accent-pri text-canvas hover:bg-accent-hov' : 'text-secondary hover:bg-surface hover:text-primary'
                }`}
              >
                <Dices className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
            {onIdeas && (
              <button
                type="button"
                onClick={onIdeas}
                disabled={inputLocked || ideasBusy}
                aria-busy={ideasBusy}
                title={ideasBusy ? 'Buscando ideias…' : 'Ideias: sugestões do que fazer agora'}
                aria-label={ideasBusy ? 'Buscando ideias' : 'Pedir ideias do que fazer agora'}
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-secondary transition-colors hover:bg-surface hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 sm:h-9 sm:w-9"
              >
                {ideasBusy
                  ? <LoaderCircle className="h-4 w-4 animate-spin text-accent-pri" aria-hidden="true" />
                  : <Sparkles className="h-4 w-4" aria-hidden="true" />}
              </button>
            )}
            <button
              type="button"
              onClick={recording ? stopRecording : transcribing ? cancelTranscription : startRecording}
              disabled={inputLocked && !transcribing}
              title={
                transcribing
                  ? 'Cancelar transcrição'
                  : recording
                    ? 'Parar gravação'
                    : 'Ditar (fala para texto)'
              }
              aria-label={
                transcribing
                  ? 'Cancelar transcrição'
                  : recording
                    ? 'Parar gravação'
                    : 'Ditar a ação com o microfone'
              }
              className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-40 sm:h-9 sm:w-9 ${
                recording || transcribing
                  ? 'animate-pulse bg-danger-600 text-white hover:bg-danger-500'
                  : 'text-secondary hover:bg-surface hover:text-primary'
              }`}
            >
              {transcribing
                ? <X className="h-4 w-4" aria-hidden="true" />
                : recording
                  ? <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                  : <Mic className="h-4 w-4" aria-hidden="true" />}
            </button>
            <button
              type="button"
              onClick={() => setWebOn((v) => !v)}
              disabled={inputLocked}
              title="Buscar na web para ancorar a cena (Wikipedia/DuckDuckGo)"
              aria-label="Buscar na web"
              aria-pressed={webOn}
              className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-40 sm:h-9 sm:w-9 ${
                webOn ? 'bg-accent-pri/15 text-accent-pri' : 'text-secondary hover:bg-surface hover:text-primary'
              }`}
            >
              <Globe className="h-4 w-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={submit}
              disabled={inputLocked || !text.trim()}
              title={disabledTurn ? 'Aguarde a sua vez' : 'Enviar (Enter)'}
              aria-label="Enviar"
              className="flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-full bg-accent-pri px-3 text-sm font-semibold text-canvas shadow-sm transition hover:bg-accent-hov disabled:cursor-not-allowed disabled:opacity-40 sm:h-9 sm:px-4"
            >
              <ArrowUp className="h-4 w-4 sm:hidden" aria-hidden="true" />
              <span className="hidden sm:inline">Enviar</span>
            </button>
          </div>
        </div>
        {micHint && (
          <p className="mt-1.5 text-xs text-warn-300/90">{micHint}</p>
        )}
      </div>
    </div>
  )
}
