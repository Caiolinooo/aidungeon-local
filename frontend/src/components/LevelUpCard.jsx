import { useEffect, useState } from 'react'
import { CircleArrowUp } from 'lucide-react'
import { api } from '../api.js'
import { chooseTitle, chooseTrait, spendAttribute } from '../api/character.js'
import Modal from './Modal.jsx'
import { btnPrimary, labelCls } from './modalUi.jsx'
import { useToast } from './Toast.jsx'
import { levelUpModel } from './levelUpView.js'

// Cartão de evolução: abre quando o turno sobe o nível. Aqui o jogador gasta
// os pontos de atributo, escolhe os traços liberados e o título que quer usar.

const PRIMARY = 'inline-flex min-h-9 items-center rounded-lg bg-accent-pri px-3 text-xs font-semibold text-canvas transition hover:bg-accent-hov disabled:opacity-40'
const CHIP = 'min-h-9 rounded-full border px-3 text-xs transition disabled:opacity-40'

function Section({ title, note, children }) {
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className={labelCls}>{title}</h3>
        {note && <span className="text-[11px] text-info">{note}</span>}
      </div>
      {children}
    </section>
  )
}

export default function LevelUpCard({ adventureId, version = 0, onClose, onOpenSheet }) {
  const toast = useToast()
  const [view, setView] = useState(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let dead = false
    api.simGet(adventureId)
      .then((next) => { if (!dead) { setView(next); setFailed(false) } })
      .catch(() => { if (!dead) setFailed(true) })
    return () => { dead = true }
  }, [adventureId, version])

  const run = async (fn) => {
    if (busy) return
    setBusy(true)
    try {
      setView(await fn())
    } catch (e) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }

  const model = levelUpModel(view)
  const heading = model ? `Nível ${model.level}` : 'Evolução'
  return (
    <Modal
      title={heading}
      icon={CircleArrowUp}
      onClose={onClose}
      minimizable={false}
      footer={model ? (
        <>
          {onOpenSheet && (
            <button type="button" onClick={onOpenSheet} className="mr-auto min-h-11 text-xs font-semibold text-accent-pri hover:underline sm:min-h-10">
              Abrir a ficha
            </button>
          )}
          <button type="button" onClick={onClose} className={btnPrimary}>
            {model.pending ? 'Gastar depois' : 'Pronto'}
          </button>
        </>
      ) : undefined}
    >
      {!model && (
        <p className="text-sm text-muted">
          {failed ? 'Não deu para carregar a ficha agora.' : view ? 'Ainda não há personagem nesta aventura.' : 'Carregando…'}
        </p>
      )}
      {model && (
        <div className="flex flex-col gap-5">
          <div className="flex items-center gap-3">
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-accent-pri/15 text-accent-pri">
              <CircleArrowUp className="h-6 w-6" aria-hidden="true" />
            </span>
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-semibold text-primary">
                {model.title || 'Seu personagem evoluiu'}
              </div>
              <div className="text-[11px] text-muted">
                {model.nextXp != null ? `${model.xp}/${model.nextXp} XP para o próximo nível` : `${model.xp} XP · nível máximo`}
              </div>
              {model.nextXp != null && (
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface">
                  <div
                    className="h-full bg-accent-pri"
                    style={{ width: `${Math.max(0, Math.min(100, (model.xp / model.nextXp) * 100))}%` }}
                  />
                </div>
              )}
            </div>
          </div>

          {(model.points.attribute > 0 || model.attributes.length > 0) && (
            <Section
              title="Atributos"
              note={model.points.attribute > 0 ? `${model.points.attribute} ponto(s) para gastar` : 'sem pontos agora'}
            >
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                {model.attributes.map((row) => (
                  <button
                    key={row.key}
                    type="button"
                    disabled={busy || !row.canRaise}
                    title={row.canRaise ? `Subir ${row.name || row.label} para ${row.next}` : (row.name || row.label)}
                    onClick={() => run(() => spendAttribute(adventureId, row.key))}
                    className="flex min-h-11 items-center justify-between gap-2 rounded-lg border border-subtle bg-surface px-3 py-2 text-left text-xs transition hover:border-accent-pri/60 disabled:cursor-default disabled:hover:border-subtle"
                  >
                    <span className="font-semibold text-primary">{row.label}</span>
                    <span className="tabular-nums text-secondary">
                      {row.value}
                      {row.canRaise && <span className="text-accent-pri"> → {row.next}</span>}
                    </span>
                  </button>
                ))}
              </div>
            </Section>
          )}

          {model.traitGroups.length > 0 && (
            <Section
              title="Traços e habilidades"
              note={model.points.trait > 0 ? `${model.points.trait} escolha(s)` : 'escolha inicial'}
            >
              {model.traitGroups.map((group) => (
                <div key={group.id} className="flex flex-col gap-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-muted">
                    {group.name}{group.free > 0 ? ' · de graça' : ''}
                  </div>
                  <ul className="flex flex-col gap-1.5">
                    {group.options.map((row) => (
                      <li key={row.name} className="flex items-start justify-between gap-3 rounded-lg border border-subtle bg-surface p-2.5">
                        <div className="min-w-0 text-xs">
                          <div className={`font-semibold ${row.locked ? 'text-muted' : 'text-primary'}`}>{row.name}</div>
                          {row.description && <div className="text-[11px] text-secondary">{row.description}</div>}
                          {row.powers.length > 0 && (
                            <div className="text-[11px] text-info">Habilidades: {row.powers.join(', ')}</div>
                          )}
                          {row.items.length > 0 && (
                            <div className="text-[11px] text-muted">Itens: {row.items.join(', ')}</div>
                          )}
                          {row.locked && <div className="text-[11px] text-warn-200">Trancado: {row.locked}</div>}
                        </div>
                        <button
                          type="button"
                          disabled={busy || Boolean(row.locked)}
                          onClick={() => run(() => chooseTrait(adventureId, row.name))}
                          className={`${PRIMARY} shrink-0`}
                        >
                          Escolher
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </Section>
          )}

          {model.titles.length > 0 && (
            <Section title="Título">
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Título do personagem">
                {model.titles.map((row) => (
                  <button
                    key={row.value || 'auto'}
                    type="button"
                    disabled={busy}
                    aria-pressed={row.selected}
                    onClick={() => { if (!row.selected) run(() => chooseTitle(adventureId, row.value)) }}
                    className={`${CHIP} ${row.selected
                      ? 'border-accent-pri bg-accent-pri/15 font-semibold text-primary'
                      : 'border-subtle text-secondary hover:border-accent-pri/60 hover:text-primary'}`}
                  >
                    {row.label}
                  </button>
                ))}
              </div>
            </Section>
          )}
        </div>
      )}
    </Modal>
  )
}
