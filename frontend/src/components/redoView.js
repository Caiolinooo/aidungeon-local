// Botão "Refazer" ao lado do desfazer: só existe enquanto há um turno desfeito
// guardado, e em mesa compartilhada só o anfitrião pode usar.

/** status = resposta de GET /adventures/{id}/redo: { available, allowed }. */
export function redoButton(status, { busy = false, generating = false } = {}) {
  const available = Boolean(status?.available)
  if (!available) return { show: false, disabled: true, title: '' }
  if (status.allowed === false) {
    return { show: true, disabled: true, title: 'Só o anfitrião pode refazer o turno' }
  }
  return { show: true, disabled: Boolean(busy || generating), title: 'Refazer o turno desfeito' }
}

/** Muda a cada turno novo, desfeito ou refeito: é quando vale perguntar de novo ao backend. */
export function redoWatchKey(actions = []) {
  const list = Array.isArray(actions) ? actions : []
  const last = list[list.length - 1]
  return `${list.length}:${last?.id ?? ''}`
}
