import { useState } from 'react'

import { applySaveAssist, askSaveAssist } from '../../api/studio.js'
import { saveProposalView } from '../worldAssist.js'

const INPUT = 'w-full rounded-lg border border-subtle bg-canvas px-2 py-1.5 text-xs text-primary outline-none focus:border-accent-pri'
const BUTTON = 'rounded-lg border border-subtle px-2 py-1 text-[11px] font-semibold text-secondary hover:border-accent-pri disabled:opacity-40'

/**
 * Pedido em texto do dono ("reviva o ferreiro", "dê 50 moedas à Marina", "crie
 * uma loja no cais", "ponha um farol no mapa"). A IA propõe mudanças em cards,
 * fichas, mundo, missões, facções, eventos e mapa; só entram depois de
 * "Confirmar" e cada uma aparece em "Edições recentes", de onde pode ser desfeita.
 */
export default function SaveAssistant({ adventureId, busy, onRun }) {
  const [text, setText] = useState('')
  const [proposal, setProposal] = useState(null)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')

  const ask = async (event) => {
    event.preventDefault()
    const request = text.trim()
    if (!request || asking) return
    setAsking(true)
    setError('')
    setDone('')
    try {
      setProposal(await askSaveAssist(adventureId, request))
    } catch (err) {
      setProposal(null)
      setError(err.message)
    } finally {
      setAsking(false)
    }
  }

  const view = saveProposalView(proposal)
  const confirm = () => onRun(async () => {
    const data = await applySaveAssist(adventureId, view.changes)
    const count = (data.applied || []).length
    setDone(count === 1 ? '1 mudança aplicada.' : `${count} mudanças aplicadas.`)
    setProposal(null)
    setText('')
    return data.sim
  })

  return (
    <div className="flex flex-col gap-2" data-testid="save-assistant">
      <div className="text-[11px] font-semibold text-secondary">Pedir uma mudança</div>
      <form className="flex flex-col gap-2" onSubmit={ask}>
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={2}
          maxLength={1200}
          placeholder="Ex.: reviva o ferreiro; dê 50 moedas à Marina; crie uma loja no cais; conclua a missão do sino; ponha um farol no mapa."
          aria-label="Pedido de mudança na partida"
          className={INPUT}
        />
        <button type="submit" disabled={busy || asking || !text.trim()} className={`self-start ${BUTTON}`}>
          {asking ? 'Aguarde…' : 'Ver proposta'}
        </button>
      </form>
      {error && <p className="break-words text-[11px] text-danger-300" role="alert">{error}</p>}
      {done && <p className="text-[11px] text-muted">{done} Veja em “Edições recentes”.</p>}
      {view && (
        <div className="flex flex-col gap-2 rounded-lg bg-elevated p-2">
          {view.reply && <p className="break-words text-xs text-secondary">{view.reply}</p>}
          <ul className="flex flex-col gap-1">
            {view.rows.map((row) => (
              <li key={row.key} className={`break-words text-xs ${row.ok ? 'text-primary' : 'text-amber-300'}`}>
                {row.ok ? '✓' : '!'} {row.tag && <span className="mr-1 rounded border border-subtle px-1 text-[10px] text-muted">{row.tag}</span>}{row.text}
              </li>
            ))}
          </ul>
          {view.rows.length === 0 && <p className="text-[11px] text-muted">Nenhuma mudança proposta.</p>}
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy || !view.canApply} className={BUTTON} onClick={confirm}>Confirmar</button>
            <button type="button" disabled={busy} className={BUTTON} onClick={() => setProposal(null)}>Descartar</button>
          </div>
        </div>
      )}
    </div>
  )
}
