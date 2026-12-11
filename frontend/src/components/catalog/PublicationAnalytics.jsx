import { useEffect, useState } from 'react'

import { getAnalytics } from '../../api/publications.js'
import { percent, ratingText } from './catalogView.js'

function Stat({ label, value }) {
  return (
    <div className="rounded-lg border border-zinc-800 p-3">
      <div className="text-xl font-semibold text-zinc-100">{value}</div>
      <div className="text-xs text-zinc-500">{label}</div>
    </div>
  )
}

// Números do autor: partidas, turnos, finais e nota por versão.
export default function PublicationAnalytics({ publication, notify }) {
  const [data, setData] = useState(null)

  useEffect(() => {
    let cancel = false
    setData(null)
    getAnalytics(publication.id)
      .then((next) => { if (!cancel) setData(next) })
      .catch((error) => { if (!cancel) notify(error.message) })
    return () => { cancel = true }
  }, [publication.id]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!data) return <p className="text-sm text-zinc-500">Carregando números…</p>
  return (
    <div className="flex flex-col gap-4" data-testid="publication-analytics">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label="Partidas" value={data.plays} />
        <Stat label="Jogadores" value={data.players} />
        <Stat label="Turnos jogados" value={data.turns} />
        <Stat label="Turnos por partida" value={String(data.turns_per_play).replace('.', ',')} />
        <Stat label="Chegaram a um final" value={`${data.completed} (${percent(data.completion)})`} />
        <Stat label="Nota" value={ratingText(data.rating_avg, data.rating_count)} />
        <Stat label="Curtidas · salvos" value={`${data.likes} · ${data.bookmarks}`} />
        <Stat label="Remixes" value={data.remixes} />
      </div>
      {data.versions.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[22rem] text-left text-sm">
            <thead className="text-xs text-zinc-500">
              <tr>
                <th className="py-1 pr-3 font-medium">Versão</th>
                <th className="py-1 pr-3 font-medium">Partidas</th>
                <th className="py-1 pr-3 font-medium">Turnos</th>
                <th className="py-1 pr-3 font-medium">Finais</th>
                <th className="py-1 font-medium">Nota</th>
              </tr>
            </thead>
            <tbody className="text-zinc-300">
              {data.versions.map((row) => (
                <tr key={row.version} className="border-t border-zinc-800">
                  <td className="py-1.5 pr-3">v{row.version || '?'}</td>
                  <td className="py-1.5 pr-3">{row.plays}</td>
                  <td className="py-1.5 pr-3">{row.turns}</td>
                  <td className="py-1.5 pr-3">{row.completed} ({percent(row.completion)})</td>
                  <td className="py-1.5">{ratingText(row.rating_avg, row.rating_count)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs text-zinc-500">
        Contam as partidas que ainda existem no servidor: uma aventura apagada pelo jogador sai da conta.
      </p>
    </div>
  )
}
