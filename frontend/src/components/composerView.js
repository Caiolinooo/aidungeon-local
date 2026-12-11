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

// Atalhos acima do compositor, a partir de GET /sim: o que está na mochila e
// não é de vestir/empunhar (consumível) e os poderes do personagem. Poder em
// recarga aparece desligado, com o tempo que falta.
export function usableChips(view) {
  if (!view || typeof view !== 'object' || !view.actor) return []
  const out = []
  const seen = new Set()
  for (const row of Array.isArray(view.items) ? view.items : []) {
    const name = clean(row?.name)
    const qty = Number(row?.qty ?? 1)
    if (!name || row?.slot || row?.equipped || !(qty > 0)) continue
    const key = `item:${name.toLocaleLowerCase('pt-BR')}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push({
      key,
      kind: 'item',
      name,
      label: qty > 1 ? `${name} ×${qty}` : name,
      hint: clean(row.description) || `Usar ${name}`,
      ready: true,
      text: useText(name),
    })
  }
  for (const row of Array.isArray(view.traits?.powers) ? view.traits.powers : []) {
    const name = clean(row?.name)
    if (!name) continue
    const key = `power:${name.toLocaleLowerCase('pt-BR')}`
    if (seen.has(key)) continue
    seen.add(key)
    const wait = Number(row.ready_in) > 0 ? Number(row.ready_in) : 0
    out.push({
      key,
      kind: 'power',
      name,
      label: name,
      hint: wait
        ? `Recarrega em ${wait} ${wait === 1 ? 'turno' : 'turnos'}`
        : clean(row.description) || `Usar ${name}`,
      ready: wait === 0,
      text: useText(name),
    })
  }
  return out
}
