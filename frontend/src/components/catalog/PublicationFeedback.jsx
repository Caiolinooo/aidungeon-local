import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Star } from 'lucide-react'

import { deleteFeedback, listFeedback, postFeedback, replyFeedback } from '../../api/publications.js'
import { cleanRating, profilePath, ratingText, timeAgo } from './catalogView.js'

const inputCls =
  'w-full rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-600'

function Stars({ value, onChange }) {
  return (
    <div className="flex items-center gap-1" role="radiogroup" aria-label="Nota de 1 a 5">
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          type="button"
          role="radio"
          aria-checked={value === n}
          aria-label={`${n} de 5`}
          disabled={!onChange}
          onClick={() => onChange?.(n)}
          className="flex h-9 w-9 items-center justify-center rounded-md enabled:hover:bg-zinc-800"
        >
          <Star className={`h-5 w-5 ${n <= value ? 'fill-current text-amber-300' : 'text-zinc-600'}`} />
        </button>
      ))}
    </div>
  )
}

// Aba de avaliações: média geral e por versão, o formulário de quem jogou,
// a resposta do autor e a remoção (o próprio, o autor e o admin).
export default function PublicationFeedback({ publication, notify }) {
  const [data, setData] = useState(null)
  const [busy, setBusy] = useState(false)
  const [form, setForm] = useState({ rating: 0, comment: '', adventure_id: '', turn_seq: '' })
  const [replyFor, setReplyFor] = useState(null)
  const [replyText, setReplyText] = useState('')

  const load = useCallback(async () => {
    setData(await listFeedback(publication.id))
  }, [publication.id])

  useEffect(() => {
    setData(null)
    load().catch((error) => { notify(error.message); setData({ items: [], summary: { versions: [] } }) })
  }, [load]) // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (fn) => {
    setBusy(true)
    try {
      await fn()
      await load()
    } catch (error) {
      notify(error.message)
    } finally {
      setBusy(false)
    }
  }

  const submit = (event) => {
    event.preventDefault()
    run(async () => {
      await postFeedback(publication.id, {
        rating: form.rating, comment: form.comment,
        adventure_id: form.adventure_id || undefined,
        turn_seq: form.adventure_id && form.turn_seq !== '' ? form.turn_seq : undefined,
      })
      setForm({ rating: 0, comment: '', adventure_id: '', turn_seq: '' })
      notify('Avaliação enviada.')
    })
  }

  if (!data) return <p className="text-sm text-zinc-500">Carregando avaliações…</p>
  const summary = data.summary || { versions: [] }
  return (
    <div className="flex flex-col gap-4" data-testid="publication-feedback">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="text-lg font-semibold text-amber-300">{ratingText(summary.average, summary.count)}</span>
        {(summary.versions || []).map((row) => (
          <span key={row.version} className="text-xs text-zinc-400">
            v{row.version}: {ratingText(row.average, row.count)}
          </span>
        ))}
      </div>

      {data.can_rate ? (
        <form onSubmit={submit} className="flex flex-col gap-2 rounded-lg border border-zinc-800 p-3">
          <span className="text-sm font-medium text-zinc-200">Sua avaliação</span>
          <Stars value={form.rating} onChange={(rating) => setForm({ ...form, rating })} />
          <textarea
            aria-label="Comentário"
            rows={3}
            maxLength={2000}
            value={form.comment}
            placeholder="O que funcionou, o que travou? (opcional)"
            onChange={(event) => setForm({ ...form, comment: event.target.value })}
            className={inputCls}
          />
          <div className="grid gap-2 sm:grid-cols-[1fr_8rem]">
            <select
              aria-label="Aventura"
              value={form.adventure_id}
              onChange={(event) => setForm({ ...form, adventure_id: event.target.value })}
              className={inputCls}
            >
              <option value="">Sem ligar a uma partida</option>
              {(data.my_adventures || []).map((adv, index) => (
                <option key={adv.id} value={adv.id}>
                  Minha partida {index + 1}{adv.version ? ` (v${adv.version})` : ''}
                </option>
              ))}
            </select>
            <input
              type="number"
              min={0}
              aria-label="Turno"
              placeholder="Turno"
              disabled={!form.adventure_id}
              value={form.turn_seq}
              onChange={(event) => setForm({ ...form, turn_seq: event.target.value })}
              className={`${inputCls} disabled:opacity-40`}
            />
          </div>
          <button
            type="submit"
            disabled={busy || !cleanRating(form.rating)}
            className="self-end rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-600 disabled:opacity-50"
          >
            Enviar avaliação
          </button>
        </form>
      ) : (
        !data.can_reply && <p className="text-sm text-zinc-500">Jogue este mundo para poder avaliar.</p>
      )}

      {data.items.length === 0 ? (
        <p className="text-sm text-zinc-500">Ninguém avaliou ainda.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {data.items.map((item) => (
            <li key={item.id} className="rounded-lg border border-zinc-800 p-3">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-zinc-500">
                <Link to={profilePath(item.username)} className="font-medium text-emerald-400 hover:underline">{item.username}</Link>
                <span className="text-amber-300">{'★'.repeat(item.rating)}<span className="text-zinc-700">{'★'.repeat(5 - item.rating)}</span></span>
                {item.version ? <span>v{item.version}</span> : null}
                {item.turn_seq != null ? <span>turno {item.turn_seq}</span> : null}
                <span>{timeAgo(item.created_at)}</span>
                {item.adventure_id && item.turn_seq != null && (
                  <Link to={`/play/${item.adventure_id}`} className="underline">abrir a partida</Link>
                )}
              </div>
              {item.comment && <p className="mt-1 whitespace-pre-wrap text-sm text-zinc-200">{item.comment}</p>}
              {item.reply && (
                <p className="mt-2 whitespace-pre-wrap border-l-2 border-emerald-800 pl-3 text-sm text-zinc-300">
                  <span className="text-xs text-zinc-500">Resposta de {item.reply_by}: </span>{item.reply}
                </p>
              )}
              {replyFor === item.id ? (
                <div className="mt-2 flex flex-col gap-2">
                  <textarea
                    aria-label="Resposta"
                    rows={2}
                    maxLength={2000}
                    value={replyText}
                    onChange={(event) => setReplyText(event.target.value)}
                    className={inputCls}
                  />
                  <div className="flex justify-end gap-2">
                    <button type="button" onClick={() => setReplyFor(null)} className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300">Cancelar</button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => run(async () => { await replyFeedback(publication.id, item.id, replyText); setReplyFor(null) })}
                      className="rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                    >
                      Responder
                    </button>
                  </div>
                </div>
              ) : (
                <div className="mt-2 flex gap-3 text-xs">
                  {data.can_reply && (
                    <button type="button" onClick={() => { setReplyFor(item.id); setReplyText(item.reply || '') }} className="text-emerald-400 hover:underline">
                      {item.reply ? 'Editar resposta' : 'Responder'}
                    </button>
                  )}
                  {item.can_delete && (
                    <button type="button" disabled={busy} onClick={() => run(() => deleteFeedback(publication.id, item.id))} className="text-red-300 hover:underline disabled:opacity-50">
                      Apagar
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
