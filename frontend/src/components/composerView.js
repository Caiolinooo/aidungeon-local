// Regras puras do compositor da partida: sugestões que vão para o campo (o
// jogador revisa antes de enviar) e os atalhos "Uso <item>" / "Uso <poder>".
// Sem React, para os testes do node --test.

const PLAYER_TYPES = ['do', 'say', 'story']
const TYPE_LABELS = { do: 'Ação', say: 'Fala', story: 'História' }

function clean(value) {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : ''
}

// Sugestão tocada → o que entra no campo. null quando não dá para usar.
export function choiceFill(choice) {
  if (!choice || typeof choice !== 'object') return null
  const text = clean(choice.text)
  if (!text || !PLAYER_TYPES.includes(choice.type)) return null
  return { type: choice.type, text }
}

// Rótulo do tipo da sugestão: o da aba do compositor (muda por gênero), senão o padrão.
export function choiceTypeLabel(type, tabs) {
  const tab = (Array.isArray(tabs) ? tabs : []).find((row) => (row?.id || row?.type) === type)
  return clean(tab?.label) || TYPE_LABELS[type] || ''
}

// Resposta de POST /choices → lista usável (o servidor manda [] quando as
// sugestões estão desligadas).
export function usableChoices(payload) {
  const rows = Array.isArray(payload?.choices) ? payload.choices : []
  return rows.filter((row) => choiceFill(row) !== null)
}

export const NO_IDEAS_TEXT = 'Sem ideias para esta cena agora.'
export const IDEAS_FAILED_TEXT = 'O narrador não trouxe ideias agora. Tente de novo em instantes.'

// Texto que o atalho põe no campo. Vai como ação normal: o turno resolve o uso.
export function useText(name) {
  const label = clean(name)
  return label ? `Uso ${label}` : ''
}

// Atalhos acima do compositor, a partir de GET /sim. Quem decide o que dá para
// usar agora é o motor (`gear.public_items`, `gear.mark_powers`): cada item e
// cada poder chega com `usable` e, quando não dá, `usable_reason`. Aqui só se
// desenha: item que entra no turno como ação (`use_as: 'action'`) e poder viram
// atalho; o que o motor recusou aparece desligado, com o motivo dele.
export function usableChips(view) {
  if (!view || typeof view !== 'object' || !view.actor) return []
  const out = []
  const seen = new Set()
  const push = (kind, row, label) => {
    const name = clean(row?.name)
    if (!name) return
    const key = `${kind}:${name.toLocaleLowerCase('pt-BR')}`
    if (seen.has(key)) return
    seen.add(key)
    const ready = row.usable === true
    out.push({
      key,
      kind,
      name,
      label: label(name),
      hint: ready
        ? clean(row.description) || `Usar ${name}`
        : clean(row.usable_reason) || 'Não dá para usar agora',
      ready,
      text: useText(name),
    })
  }
  for (const row of Array.isArray(view.items) ? view.items : []) {
    if (row?.use_as !== 'action') continue
    const qty = Number(row.qty ?? 1)
    push('item', row, (name) => (qty > 1 ? `${name} ×${qty}` : name))
  }
  for (const row of Array.isArray(view.traits?.powers) ? view.traits.powers : []) {
    push('power', row, (name) => name)
  }
  return out
}
