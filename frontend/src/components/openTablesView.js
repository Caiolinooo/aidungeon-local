// Mesas abertas na Home: textos do cartão.

export function tableLine(table = {}) {
  const n = Number(table.players) || 0
  return `Mesa de ${table.owner || 'alguém'} · ${n} ${n === 1 ? 'jogador' : 'jogadores'}`
}

export function joinLabel(table = {}, busy = false) {
  if (busy) return 'Entrando…'
  return table.joined ? 'Voltar à mesa' : 'Entrar na mesa'
}
