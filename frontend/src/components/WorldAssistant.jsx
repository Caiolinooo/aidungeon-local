import { useCallback, useEffect, useState } from 'react'

import { applyWorldAssist, askWorldAssist, listWorldAssist, undoWorldAssist } from '../api/studio.js'
import { entryRows, historyOf, proposalView } from './worldAssist.js'

const BTN = 'rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50'
const TONE = { add: 'text-emerald-300', remove: 'text-red-300', change: 'text-amber-300' }

function Proposal({ view, busy, onApply, onDiscard }) {
  if (view.empty) return null
  return (
    <div className="mt-2 rounded-lg border border-zinc-700 bg-zinc-950 p-3 text-xs" data-testid="world-assist-proposal">
      <p className="font-medium text-zinc-200">O que muda no mundo</p>
      <ul className="mt-2 flex flex-col gap-2">
        {view.lines.map((line) => (
          <li key={line.key} className="break-words">
            <span className={TONE[line.tone]}>{line.mark} {line.text}</span>
            {line.before && <div className="mt-0.5 text-zinc-500 line-through">{line.before}</div>}
            {line.after && <div className="mt-0.5 text-zinc-300">{line.after}</div>}
          </li>
        ))}
      </ul>
      {view.errors.map((text) => <p key={text} role="alert" className="mt-2 break-words text-red-400">{text}</p>)}
      {view.warnings.map((text) => <p key={text} className="mt-2 break-words text-amber-400">{text}</p>)}
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          disabled={busy || !view.canApply}
          onClick={onApply}
          className="rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-600 disabled:opacity-50"
        >
          Aplicar no mundo
        </button>
        <button type="button" disabled={busy} onClick={onDiscard} className={BTN}>Descartar</button>
      </div>
      {!view.canApply && view.errors.length > 0 && (
        <p className="mt-2 text-zinc-500">Esta proposta não passa na validação. Peça de novo com outras palavras.</p>
      )}
    </div>
  )
}

/**
 * Assistente que edita o mundo salvo do cenário. Cada pedido vira uma proposta
 * com o que muda; nada é gravado antes de "Aplicar no mundo", e cada mudança
 * aplicada pode ser desfeita. `onChange` avisa a página para recarregar o editor.
 */
export default function WorldAssistant({ scenarioId, onChange }) {
  const [open, setOpen] = useState(false)
  const [messages, setMessages] = useState([])
  const [proposal, setProposal] = useState(null)
  const [text, setText] = useState('')
  const [entries, setEntries] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(
    () => listWorldAssist(scenarioId).then((data) => setEntries(data.entries || [])).catch(() => setEntries([])),
    [scenarioId],
  )
  useEffect(() => { if (open) load() }, [open, load])

  const run = async (fn) => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await fn()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const ask = (event) => {
    event.preventDefault()
    const request = text.trim()
    if (!request) return
    run(async () => {
      const data = await askWorldAssist(scenarioId, { request, history: historyOf(messages) })
      setMessages((list) => [...list, { role: 'user', content: request }, { role: 'assistant', content: data.reply || 'Veja a proposta abaixo.' }])
      setProposal({ ...data, request })
      setText('')
    })
  }

  const apply = () => run(async () => {
    const data = await applyWorldAssist(scenarioId, { patch: proposal.patch, request: proposal.request })
    setEntries(data.entries || [])
    setProposal(null)
    setMessages((list) => [...list, { role: 'assistant', content: 'Mudança aplicada no mundo.' }])
    onChange?.()
  })

  const undo = (entryId) => run(async () => {
    const data = await undoWorldAssist(scenarioId, entryId)
    setEntries(data.entries || [])
    onChange?.()
  })

  const reset = () => { setMessages([]); setProposal(null); setError('') }
  const view = proposalView(proposal)
  const rows = entryRows(entries)

  return (
    <div className="mt-6 rounded-xl border border-zinc-800 p-4" data-testid="world-assistant">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center justify-between text-left text-sm font-semibold text-zinc-200"
      >
        Assistente do mundo
        <span className="text-xs text-zinc-500">{open ? 'fechar' : 'abrir'}</span>
      </button>
      {open && (
        <div className="mt-3 flex flex-col gap-2">
          <p className="text-xs text-zinc-500">
            Diga o que mudar no mundo salvo deste cenário. Você vê a proposta antes; nada é gravado sem a sua confirmação.
          </p>
          {messages.length > 0 && (
            <ul className="flex max-h-72 flex-col gap-2 overflow-y-auto rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-xs">
              {messages.map((item, index) => (
                <li key={index} className={`break-words ${item.role === 'user' ? 'text-zinc-200' : 'text-zinc-400'}`}>
                  <span className="text-zinc-500">{item.role === 'user' ? 'Você: ' : 'Assistente: '}</span>{item.content}
                </li>
              ))}
            </ul>
          )}
          {view && <Proposal view={view} busy={busy} onApply={apply} onDiscard={() => setProposal(null)} />}
          <form onSubmit={ask} className="flex flex-col gap-2">
            <textarea
              value={text}
              onChange={(event) => setText(event.target.value)}
              rows={3}
              maxLength={2000}
              placeholder="Ex.: troque a recompensa da primeira missão por 80 de ouro e crie uma facção de contrabandistas."
              aria-label="Pedido ao assistente do mundo"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-900 p-3 text-sm text-zinc-200 outline-none focus:border-emerald-600"
            />
            <div className="flex flex-wrap gap-2">
              <button type="submit" disabled={busy || !text.trim()} className={BTN}>{busy ? 'Aguarde…' : 'Pedir proposta'}</button>
              <button type="button" disabled={busy || (messages.length === 0 && !proposal)} onClick={reset} className={BTN}>Nova conversa</button>
            </div>
          </form>
          {error && <p role="alert" className="break-words text-xs text-red-400">{error}</p>}
          {rows.length > 0 && (
            <div className="mt-2">
              <p className="text-xs font-medium text-zinc-300">Mudanças aplicadas</p>
              <ul className="mt-1 flex flex-col gap-1">
                {rows.map((row) => (
                  <li key={row.id} className="flex items-start justify-between gap-2 rounded-lg border border-zinc-800 p-2 text-xs">
                    <div className="min-w-0">
                      <div className={`break-words ${row.state === 'undone' ? 'text-zinc-500 line-through' : 'text-zinc-200'}`}>{row.title}</div>
                      {row.lines.slice(0, 4).map((line) => <div key={line} className="break-words text-zinc-500">{line}</div>)}
                      {row.lines.length > 4 && <div className="text-zinc-500">e mais {row.lines.length - 4}</div>}
                      {row.hint && <div className="text-zinc-500">{row.hint}</div>}
                    </div>
                    {row.state === 'open' && (
                      <button type="button" disabled={busy} onClick={() => undo(row.id)} className={`shrink-0 ${BTN}`} aria-label={`Desfazer: ${row.title}`}>
                        Desfazer
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
