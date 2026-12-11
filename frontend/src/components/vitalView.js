// Estado perto da morte do personagem do jogador, como a barra da cena e o
// Diário mostram: "Quase morto", "Morrendo (2)", "Caído".

const LABELS = { near_death: 'Quase morto', dying: 'Morrendo', down: 'Caído', dead: 'Morto' }

// `row`: o actor da HUD, uma linha do grupo ou `view.vital`.
export function vitalView(row) {
  if (!row || typeof row !== 'object') return null
  let state = typeof row.state === 'string' && LABELS[row.state] ? row.state : ''
  // Backend antigo só manda `down`.
  if (!state && row.down === true) state = 'down'
  if (!state) return null
  const turns = Number(row.dying_turns)
  const left = state === 'dying' && Number.isFinite(turns) && turns > 0 ? Math.trunc(turns) : null
  const label = LABELS[state]
  const detail = state === 'dying'
    ? `${left ?? 'poucos'} turno(s) para ser curado ou socorrido por um aliado`
    : state === 'near_death' ? 'mais um golpe pode derrubar você' : ''
  return {
    state,
    label: left != null ? `${label} (${left})` : label,
    turns: left,
    detail,
    hint: detail ? `${label}: ${detail}.` : label,
  }
}
