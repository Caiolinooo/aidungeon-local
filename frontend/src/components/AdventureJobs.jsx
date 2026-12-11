import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  AlertCircle,
  Check,
  ListChecks,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  X,
} from 'lucide-react'
import { api } from '../api.js'
import { jobTypeLabel } from '../sceneClip.js'
import { useDialog } from '../hooks/useDialog.js'
import { backdropCls, headerBtnCls, panelTitleCls } from './modalUi.jsx'
import { useToast } from './Toast.jsx'

const ACTIVE_STATUSES = new Set(['preparing', 'pending', 'running'])
const FINISHED_STATUSES = new Set(['done', 'error', 'canceled'])

const STATUS_LABELS = {
  preparing: 'Preparando',
  pending: 'Na fila',
  running: 'Executando',
  done: 'Concluído',
  error: 'Falhou',
  canceled: 'Cancelado',
}

const STATUS_CLASSES = {
  preparing: 'border-warn-500/30 bg-warn-500/10 text-warn-200',
  pending: 'border-subtle bg-elevated text-secondary',
  running: 'border-info/30 bg-info/10 text-info',
  done: 'border-success/30 bg-success/10 text-success',
  error: 'border-danger-700/40 bg-danger-800/15 text-danger-300',
  canceled: 'border-subtle bg-elevated/60 text-muted',
}

const TYPE_LABELS = {
  character_portrait: 'Retrato de personagem',
  character_turnaround: 'Referências 360°',
  scene_backdrop: 'Fundo da cena',
  see_image: 'Imagem da cena',
  scene_clip: jobTypeLabel('scene_clip'),
  turnaround_clip: jobTypeLabel('turnaround_clip'),
  npc_day_tick: 'Simulação do dia',
  npc_profile: 'Perfil dos personagens',
  world_chronicle: 'Crônica do dia',
  card_assets: 'Imagens da ficha',
}

const CONFIG_ERROR_MESSAGE = 'Corrija a configuração de imagem antes de gerar novamente.'
const HEARTBEAT_STALE_MS = 15000

function formatDate(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}

function formatElapsed(ms) {
  const total = Math.max(0, Math.floor(ms / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  if (hours > 0) return minutes ? `${hours} h ${minutes} min` : `${hours} h`
  if (minutes > 0) return seconds ? `${minutes} min ${seconds} s` : `${minutes} min`
  return `${seconds} s`
}

function timeMs(value) {
  if (!value || typeof value !== 'string') return NaN
  const time = new Date(value).getTime()
  return Number.isNaN(time) ? NaN : time
}

function jobResultCode(job) {
  // Jobs antigos podem ter result.code="error" e o código real só em `error`.
  if (typeof job?.error === 'string' && job.error.startsWith('config_error:')) {
    return 'config_error'
  }
  const result = job?.result
  if (result && typeof result === 'object' && typeof result.code === 'string') {
    return result.code
  }
  return typeof job?.error === 'string' ? job.error.split(':', 1)[0] : ''
}

function jobHeartbeat(job) {
  if (typeof job?.heartbeat_at === 'string' && job.heartbeat_at) return job.heartbeat_at
  const payload = job?.payload
  if (payload && typeof payload === 'object' && typeof payload.heartbeat_at === 'string') {
    return payload.heartbeat_at
  }
  return ''
}

export default function AdventureJobs({
  adventureId,
  onJobsChange,
  onRetrySee,
  watching = false,
}) {
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [jobs, setJobs] = useState([])
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [busyId, setBusyId] = useState(null)
  const inFlightRef = useRef(null)
  const mountedRef = useRef(true)
  const adventureRef = useRef(adventureId)
  adventureRef.current = adventureId

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const fetchJobs = useCallback(async () => {
    if (!adventureId || inFlightRef.current === adventureId) return
    inFlightRef.current = adventureId
    setLoading(true)
    try {
      const list = await api.listJobs(adventureId)
      if (!mountedRef.current || adventureRef.current !== adventureId) return
      const next = Array.isArray(list) ? list : []
      setJobs(next)
      setLoadError('')
    } catch (e) {
      if (mountedRef.current && adventureRef.current === adventureId) {
        setLoadError(e.message || 'Não foi possível carregar as tarefas.')
      }
    } finally {
      if (inFlightRef.current === adventureId) inFlightRef.current = null
      if (mountedRef.current && adventureRef.current === adventureId) setLoading(false)
    }
  }, [adventureId])

  useEffect(() => {
    setJobs([])
    setLoadError('')
    setLoading(false)
    fetchJobs()
  }, [fetchJobs])

  useEffect(() => {
    onJobsChange?.(jobs)
  }, [jobs, onJobsChange])

  // Esc fecha, Tab fica dentro do painel e o foco volta ao botão que abriu.
  const dialogRef = useDialog(open, () => setOpen(false))

  // Um único poll atende ao painel aberto e ao See; o bus cobre a atualização em segundo plano.
  useEffect(() => {
    if (!open && !watching) return undefined
    fetchJobs()
    const timer = window.setInterval(fetchJobs, 1500)
    return () => window.clearInterval(timer)
  }, [open, watching, fetchJobs])

  useEffect(() => {
    const onLive = (event) => {
      const detail = event.detail || {}
      if (detail.adventureId === adventureId && detail.type === 'job_changed') fetchJobs()
    }
    window.addEventListener('aidungeon-live', onLive)
    return () => window.removeEventListener('aidungeon-live', onLive)
  }, [adventureId, fetchJobs])

  const cancel = async (job) => {
    if (!ACTIVE_STATUSES.has(job.status) || busyId) return
    setBusyId(job.id)
    try {
      const updated = await api.cancelJob(job.id)
      setJobs((prev) => prev.map((item) => (
        item.id === job.id ? { ...item, ...(updated || {}), status: updated?.status || 'canceled' } : item
      )))
      toast(updated?.status === 'canceled' ? 'Tarefa cancelada.' : 'Cancelamento solicitado.', 'ok')
      fetchJobs()
    } catch (e) {
      toast(e.message || 'Não foi possível cancelar a tarefa.')
      fetchJobs()
    } finally {
      setBusyId(null)
    }
  }

  const canRetry = (job) => {
    if (!FINISHED_STATUSES.has(job.status) || job.status === 'done') return false
    // config_error exige correção da imagem. job_timeout continua recuperável.
    if (jobResultCode(job) === 'config_error') return false
    if (job.type === 'scene_backdrop') return true
    if (job.type === 'character_portrait') return Boolean(job.ref_id)
    return job.type === 'see_image' && Boolean(onRetrySee)
  }

  const retry = async (job) => {
    if (!canRetry(job) || busyId) return
    setBusyId(job.id)
    try {
      if (job.type === 'scene_backdrop') {
        await api.syncScene(adventureId, { retry: true })
      } else if (job.type === 'character_portrait') {
        await api.regeneratePortrait(adventureId, job.ref_id, {
          source: job.payload?.force_reference ? 'reference' : 'anchor',
        })
      } else {
        await onRetrySee(job)
      }
      toast('Nova tentativa iniciada.', 'ok')
      fetchJobs()
    } catch (e) {
      toast(e.message || 'Não foi possível tentar novamente.')
    } finally {
      setBusyId(null)
    }
  }

  const activeCount = jobs.filter((job) => ACTIVE_STATUSES.has(job.status)).length
  const sortedJobs = [...jobs].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
  const visibleJobs = sortedJobs.slice(0, 30)
  // O poll de 1,5 s (painel aberto ou See) já volta a renderizar; o relógio usa esse ciclo.
  const now = Date.now()

  return (
    <div className="relative shrink-0">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-label="Central de tarefas da aventura"
        aria-expanded={open}
        title="Tarefas de imagem e simulação"
        className="relative flex h-10 w-10 items-center justify-center rounded-full text-secondary transition hover:bg-elevated hover:text-primary"
      >
        {activeCount > 0
          ? <LoaderCircle className="h-4 w-4 animate-spin text-accent-pri" />
          : <ListChecks className="h-4 w-4 text-accent-pri" />}
        {activeCount > 0 && (
          <span className="absolute -right-1 -top-1 flex min-w-4 items-center justify-center rounded-full bg-accent-pri px-1 text-[9px] font-bold leading-4 text-canvas">
            {activeCount}
          </span>
        )}
      </button>

      {open && createPortal(
        <div className="fixed inset-0 z-50">
          <button
            type="button"
            tabIndex={-1}
            className={`absolute inset-0 cursor-default ${backdropCls}`}
            aria-label="Fechar central de tarefas"
            onClick={() => setOpen(false)}
          />
        <section
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-label="Tarefas da aventura"
          tabIndex={-1}
          className="absolute inset-y-0 right-0 z-10 flex h-full max-h-[100dvh] w-[min(22rem,calc(100%-1rem))] min-w-0 max-w-full flex-col overflow-hidden border-l border-subtle bg-surface shadow-2xl outline-none"
        >
          <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle py-1.5 pl-4 pr-1.5">
            <div className="flex min-w-0 items-center gap-2.5">
              <ListChecks className="h-5 w-5 shrink-0 text-accent-pri" aria-hidden="true" />
              <div className="min-w-0">
                <h2 className={panelTitleCls}>Tarefas da aventura</h2>
                <p className="truncate text-xs text-muted">Imagens e tarefas em segundo plano</p>
              </div>
            </div>
            <div className="flex shrink-0 items-center">
              <button
                type="button"
                onClick={fetchJobs}
                disabled={loading}
                aria-label="Atualizar tarefas"
                title="Atualizar tarefas"
                data-dialog-chrome=""
                className={headerBtnCls}
              >
                <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
              </button>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="Fechar central de tarefas"
                className={headerBtnCls}
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
          </div>

          {loadError && (
            <div role="alert" className="flex shrink-0 items-start gap-2 border-b border-danger-700/30 bg-danger-800/10 px-3 py-2 text-xs text-danger-300">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{loadError} Use o botão atualizar para tentar de novo.</span>
            </div>
          )}

          <div className="min-h-0 overflow-y-auto p-2">
            {visibleJobs.length === 0 && !loading ? (
              <p className="px-3 py-8 text-center text-xs text-muted">Nenhuma tarefa registrada nesta aventura.</p>
            ) : (
              <ul className="space-y-2">
                {visibleJobs.map((job) => {
                  const active = ACTIVE_STATUSES.has(job.status)
                  const busy = busyId === job.id
                  const superseded = job.status === 'canceled' && job.error === 'superseded'
                  const preempted = job.status === 'canceled' && job.error === 'preempted for a new action'
                  const configError = jobResultCode(job) === 'config_error'
                  const startedMs = job.status === 'running' ? timeMs(job.started_at) : NaN
                  const heartbeatMs = job.status === 'running' ? timeMs(jobHeartbeat(job)) : NaN
                  const elapsedLabel = Number.isNaN(startedMs) ? '' : formatElapsed(now - startedMs)
                  const stalledFor = !Number.isNaN(heartbeatMs) && now - heartbeatMs > HEARTBEAT_STALE_MS
                    ? formatElapsed(now - heartbeatMs)
                    : ''
                  return (
                    <li key={job.id} className="rounded-lg border border-subtle bg-elevated/35 p-2.5">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-xs font-semibold text-primary">{TYPE_LABELS[job.type] || job.type}</p>
                          <p className="mt-0.5 truncate font-mono text-[10px] text-muted" title={job.id}>#{job.id}</p>
                        </div>
                        <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${STATUS_CLASSES[job.status] || 'border-subtle text-secondary'}`}>
                          {active && <LoaderCircle className="mr-1 inline h-2.5 w-2.5 animate-spin" />}
                          {job.status === 'done' && <Check className="mr-1 inline h-2.5 w-2.5" />}
                          {superseded ? 'Substituído' : preempted ? 'Nova ação priorizada' : (STATUS_LABELS[job.status] || job.status)}
                        </span>
                      </div>

                      {configError && (
                        <p role="alert" className="mt-2 whitespace-pre-wrap break-words rounded-md bg-danger-800/10 p-2 text-[11px] leading-relaxed text-danger-300">
                          {CONFIG_ERROR_MESSAGE}
                        </p>
                      )}
                      {job.error && !superseded && !preempted && !configError && (
                        <p role="alert" className="mt-2 whitespace-pre-wrap break-words rounded-md bg-danger-800/10 p-2 text-[11px] leading-relaxed text-danger-300">
                          {String(job.error)}
                        </p>
                      )}
                      {superseded && (
                        <p className="mt-2 text-[11px] text-muted">Uma animação mais recente desta imagem assumiu a fila.</p>
                      )}
                      {preempted && (
                        <p className="mt-2 text-[11px] text-muted">A animação automática foi interrompida para sua nova ação responder primeiro.</p>
                      )}

                      {(elapsedLabel || stalledFor) && (
                        <p className="mt-1.5 text-[10px] leading-relaxed text-muted">
                          {elapsedLabel ? <span>em execução há {elapsedLabel}</span> : null}
                          {stalledFor ? (
                            <span>{elapsedLabel ? ' · ' : ''}sem progresso há {stalledFor}</span>
                          ) : null}
                        </p>
                      )}

                      <div className="mt-2 flex items-center justify-between gap-2">
                        <span className="text-[10px] text-muted">{formatDate(job.created_at)}</span>
                        <div className="flex gap-1.5">
                          {canRetry(job) && (
                            <button
                              type="button"
                              onClick={() => retry(job)}
                              disabled={Boolean(busyId)}
                              className="flex items-center gap-1 rounded-md border border-subtle px-2 py-1 text-[10px] font-semibold text-secondary hover:bg-elevated hover:text-primary disabled:opacity-40"
                            >
                              <RotateCcw className={`h-3 w-3 ${busy ? 'animate-spin' : ''}`} />
                              Tentar de novo
                            </button>
                          )}
                          {active && (
                            <button
                              type="button"
                              onClick={() => cancel(job)}
                              disabled={Boolean(busyId)}
                              className="flex items-center gap-1 rounded-md border border-danger-700/40 px-2 py-1 text-[10px] font-semibold text-danger-300 hover:bg-danger-800/20 disabled:opacity-40"
                            >
                              <X className="h-3 w-3" />
                              {busy ? 'Cancelando…' : 'Cancelar'}
                            </button>
                          )}
                        </div>
                      </div>
                    </li>
                  )
                })}
              </ul>
            )}
            {sortedJobs.length > visibleJobs.length && (
              <p className="px-2 pb-1 pt-3 text-center text-[10px] text-muted">
                Mostrando as 30 tarefas mais recentes de {sortedJobs.length}.
              </p>
            )}
          </div>
        </section>
        </div>, document.body)}
    </div>
  )
}
