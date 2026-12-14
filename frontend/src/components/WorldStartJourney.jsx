import { useEffect, useId, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowLeft, ArrowRight, Check, Compass } from 'lucide-react'

import { api } from '../api.js'
import Modal from './Modal.jsx'
import { btnPrimary, btnSecondary } from './modalUi.jsx'
import StartingCharacter from './StartingCharacter.jsx'
import { useToast } from './Toast.jsx'
import { coverSrc, fallbackArt, initialOf } from '../pages/homeEntry.js'
import {
  CUSTOM_START, CUSTOM_START_MAX, STEP_LABELS, adventurePayload, journeyStarts, journeySteps, journeySummary,
} from './worldStartJourney.js'
import { listHeroes } from '../api/heroes.js'

const focusRing =
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-pri'

const STEP_HINTS = {
  mode: 'Como o mundo vai tratar risco e desafio.',
  start: 'Onde a história abre.',
  character: 'Quem você vai ser nesta aventura.',
  ready: 'Confira e comece quando quiser.',
}

/**
 * Painel de jornada para começar um mundo, nativo (kind="scenario") ou
 * publicado (kind="publication", jogado pelo snapshot). A capa fica visível o
 * tempo todo; cada etapa tem um foco, Voltar e um passo final explícito.
 */
export default function WorldStartJourney({ kind, id, version, source, title, description, cover, note, onClose }) {
  const toast = useToast()
  const navigate = useNavigate()
  const [heroes, setHeroes] = useState([])
  const steps = journeySteps(source, { heroes })
  const starts = journeyStarts(source)
  const summary = source?.world_summary || null
  const [index, setIndex] = useState(0)
  const [reached, setReached] = useState(0)
  const [hero, setHero] = useState({})
  const [startId, setStartId] = useState(starts[0]?.id || '')
  const [customStart, setCustomStart] = useState('')
  const [creating, setCreating] = useState(false)
  const headingRef = useRef(null)
  const stepsRef = useRef(null)
  const moved = useRef(false)
  const headingId = useId()
  const step = steps[index]
  const last = index === steps.length - 1

  // Foco no título da etapa ao avançar/voltar (não na abertura: o Modal já cuida dela).
  useEffect(() => {
    if (!moved.current) return
    headingRef.current?.focus()
    // No celular a trilha de etapas rola de lado: mantém a etapa atual à vista.
    stepsRef.current?.querySelector('[aria-current="step"]')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [index])

  // Heróis salvos da conta: sem eles a etapa Personagem só aparece se o mundo pedir.
  useEffect(() => {
    let alive = true
    listHeroes().then((list) => { if (alive) setHeroes(list) }).catch(() => {})
    return () => { alive = false }
  }, [])

  // A lista de etapas pode crescer quando os heróis chegam: fica na mesma etapa.
  const stepKey = steps.join(',')
  const shown = useRef(step)
  useEffect(() => {
    const at = steps.indexOf(shown.current)
    if (at >= 0 && at !== index) {
      setIndex(at)
      setReached((r) => Math.max(r, at))
    }
  }, [stepKey]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { shown.current = steps[index] }, [index]) // eslint-disable-line react-hooks/exhaustive-deps

  const go = (next) => {
    const target = Math.max(0, Math.min(steps.length - 1, next))
    moved.current = true
    setIndex(target)
    setReached((r) => Math.max(r, target))
  }

  const begin = async () => {
    setCreating(true)
    try {
      const adventure = await api.createAdventure(adventurePayload({ kind, source, id, version, hero, startId, customStart }))
      navigate(`/play/${adventure.id}`)
    } catch (error) {
      toast(error.message)
      setCreating(false)
    }
  }

  return (
    <Modal
      title={title}
      icon={Compass}
      onClose={onClose}
      wide
      minimizable={false}
      footer={(
        <>
          <button
            type="button"
            onClick={index === 0 ? onClose : () => go(index - 1)}
            disabled={creating}
            className={`${btnSecondary} mr-auto ${focusRing}`}
          >
            {index > 0 && <ArrowLeft className="h-4 w-4" aria-hidden="true" />}
            {index === 0 ? 'Cancelar' : 'Voltar'}
          </button>
          {last ? (
            <button type="button" onClick={begin} disabled={creating} className={`${btnPrimary} ${focusRing}`}>
              {creating ? 'Criando…' : 'Começar aventura'}
            </button>
          ) : (
            <button type="button" onClick={() => go(index + 1)} className={`${btnPrimary} ${focusRing}`}>
              Continuar
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </>
      )}
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)] sm:gap-5">
        <aside className="flex flex-col gap-3 sm:sticky sm:top-0 sm:self-start">
          <JourneyCover src={coverSrc(cover)} title={title} />
          <ol ref={stepsRef} className="flex gap-1 sm:flex-col" aria-label="Etapas para começar">
            {steps.map((s, i) => {
              const current = i === index
              const open = i <= reached && !creating
              return (
                <li key={s} className={`min-w-0 ${current ? 'shrink-0' : 'flex-1 sm:flex-none'}`}>
                  <button
                    type="button"
                    onClick={() => go(i)}
                    disabled={!open || current}
                    aria-current={current ? 'step' : undefined}
                    aria-label={STEP_LABELS[s]}
                    className={`flex min-h-10 w-full items-center justify-center gap-2 rounded-full px-2.5 text-left text-xs font-medium transition sm:min-h-9 sm:justify-start sm:rounded-lg ${focusRing} ${
                      current
                        ? 'bg-accent-pri/15 text-accent-pri'
                        : open
                          ? 'text-secondary hover:bg-surface hover:text-primary'
                          : 'text-muted opacity-60'
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[10px] ${
                        current ? 'border-accent-pri bg-accent-pri text-canvas' : i < reached ? 'border-accent-pri/60 text-accent-pri' : 'border-subtle'
                      }`}
                    >
                      {i < index ? <Check className="h-3 w-3" /> : i + 1}
                    </span>
                    <span className={`truncate ${current ? '' : 'hidden sm:inline'}`}>{STEP_LABELS[s]}</span>
                  </button>
                </li>
              )
            })}
          </ol>
        </aside>

        <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-4">
          <header>
            <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-accent-gld">
              Etapa {index + 1} de {steps.length}
            </p>
            <h3 id={headingId} ref={headingRef} tabIndex={-1} className="font-prose text-xl font-semibold text-primary outline-none">
              {STEP_LABELS[step]}
            </h3>
            <p className="text-sm text-secondary">{STEP_HINTS[step]}</p>
          </header>

          {step === 'mode' && <StartingCharacter part="mode" summary={summary} value={hero} onChange={setHero} />}

          {step === 'start' && (
            <div className="flex flex-col gap-2" role="radiogroup" aria-label="Começo da história">
              {starts.length === 0 && (
                <label
                  className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent-pri ${
                    startId !== CUSTOM_START ? 'border-accent-pri bg-accent-pri/10' : 'border-subtle hover:border-accent-pri/50 hover:bg-surface'
                  }`}
                >
                  <input
                    type="radio"
                    name="journey-start"
                    checked={startId !== CUSTOM_START}
                    onChange={() => setStartId('')}
                    className="mt-1 accent-accent-600"
                  />
                  <span className="min-w-0">
                    <span className="block text-sm font-medium text-primary">Sem abertura</span>
                    <span className="text-xs text-muted">Este mundo não traz um começo pronto: você define a primeira cena jogando.</span>
                  </span>
                </label>
              )}
              {starts.map((item, i) => (
                <label
                  key={item.id}
                  className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent-pri ${
                    startId === item.id ? 'border-accent-pri bg-accent-pri/10' : 'border-subtle hover:border-accent-pri/50 hover:bg-surface'
                  }`}
                >
                  <input
                    type="radio"
                    name="journey-start"
                    checked={startId === item.id}
                    onChange={() => setStartId(item.id)}
                    className="mt-1 accent-accent-600"
                  />
                  <span className="min-w-0">
                    <span className="block text-sm font-medium text-primary">
                      {item.title}
                      {i === 0 ? ' · padrão' : ''}
                    </span>
                    <span className="line-clamp-4 text-xs text-muted">{item.text}</span>
                  </span>
                </label>
              ))}
              <label
                className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent-pri ${
                  startId === CUSTOM_START ? 'border-accent-pri bg-accent-pri/10' : 'border-subtle hover:border-accent-pri/50 hover:bg-surface'
                }`}
              >
                <input
                  type="radio"
                  name="journey-start"
                  checked={startId === CUSTOM_START}
                  onChange={() => setStartId(CUSTOM_START)}
                  className="mt-1 accent-accent-600"
                />
                <span className="min-w-0">
                  <span className="block text-sm font-medium text-primary">Escrever minha abertura</span>
                  <span className="text-xs text-muted">Seu texto abre a história no lugar do começo do mundo.</span>
                </span>
              </label>
              {startId === CUSTOM_START && (
                <div className="flex flex-col gap-1">
                  <textarea
                    aria-label="Sua abertura"
                    value={customStart}
                    onChange={(e) => setCustomStart(e.target.value.slice(0, CUSTOM_START_MAX))}
                    maxLength={CUSTOM_START_MAX}
                    rows={7}
                    placeholder="Escreva a primeira cena: onde você está, o que acontece, quem está por perto."
                    className={`w-full resize-y rounded-lg border border-subtle bg-surface p-3 font-prose text-sm text-primary placeholder:text-muted ${focusRing}`}
                  />
                  <p className="flex justify-between gap-2 text-xs text-muted" aria-live="polite">
                    <span>{customStart.trim() ? '' : 'Em branco, a história usa o começo padrão do mundo.'}</span>
                    <span className={customStart.length >= CUSTOM_START_MAX ? 'text-amber-400' : ''}>
                      {customStart.length} / {CUSTOM_START_MAX}
                    </span>
                  </p>
                </div>
              )}
            </div>
          )}

          {step === 'character' && (
            <StartingCharacter part="character" summary={summary} value={hero} onChange={setHero} heroes={heroes} />
          )}

          {step === 'ready' && (
            <div className="flex flex-col gap-3">
              {description && <p className="line-clamp-6 whitespace-pre-wrap text-sm text-secondary">{description}</p>}
              <ReadySummary rows={journeySummary(source, { hero, startId, customStart, heroes })} steps={steps} onEdit={go} disabled={creating} />
              {note && <p className="text-xs text-muted">{note}</p>}
            </div>
          )}
        </section>
      </div>
    </Modal>
  )
}

function JourneyCover({ src, title }) {
  const [broken, setBroken] = useState(false)
  const show = src && !broken
  return (
    <div
      className="relative aspect-[16/7] w-full overflow-hidden rounded-xl border border-subtle sm:aspect-[3/4]"
      style={show ? undefined : { background: fallbackArt(title) }}
    >
      {show ? (
        <img src={src} alt="" className="h-full w-full object-cover" onError={() => setBroken(true)} />
      ) : (
        <span aria-hidden="true" className="absolute inset-0 flex items-center justify-center font-prose text-5xl font-semibold text-white/80">
          {initialOf(title)}
        </span>
      )}
      <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/80 to-transparent p-3">
        <p className="line-clamp-2 font-prose text-base font-semibold leading-snug text-white">{title}</p>
      </div>
    </div>
  )
}

function ReadySummary({ rows, steps, onEdit, disabled }) {
  if (!rows.length) return null
  return (
    <dl className="divide-y divide-subtle rounded-xl border border-subtle">
      {rows.map((row) => {
        const at = steps.indexOf(row.step)
        return (
          <div key={row.step} className="flex items-center justify-between gap-3 px-3 py-2">
            <div className="min-w-0">
              <dt className="text-[11px] uppercase tracking-wide text-muted">{row.label}</dt>
              <dd className="truncate text-sm text-primary">{row.value}</dd>
            </div>
            {at >= 0 && (
              <button
                type="button"
                onClick={() => onEdit(at)}
                disabled={disabled}
                aria-label={`Alterar ${row.label.toLowerCase()}`}
                className={`min-h-9 shrink-0 rounded-lg px-2 text-xs font-medium text-accent-pri hover:bg-surface disabled:opacity-50 ${focusRing}`}
              >
                Alterar
              </button>
            )}
          </div>
        )
      })}
    </dl>
  )
}
