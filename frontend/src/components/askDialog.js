// Perguntas ao jogador sem window.confirm / window.prompt: quem chama recebe uma
// promessa; o <AskDialogHost /> (montado uma vez no App) mostra uma pergunta por
// vez, no Modal do jogo. Sem host montado (teste, tela fora do App) cai no
// diálogo nativo do navegador, com o mesmo resultado.

let current = null
const queue = []
const listeners = new Set()

function emit() {
  for (const listener of listeners) listener()
}

function pump() {
  if (current || queue.length === 0) return
  current = queue.shift()
  emit()
}

export function subscribeAsk(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function currentAsk() {
  return current
}

// Responde a pergunta aberta: true/false para confirmação, texto ou null para
// a de texto. Chamadas a mais (duplo clique, Esc depois do botão) são ignoradas.
export function settleAsk(id, value) {
  if (!current || current.id !== id) return
  const done = current
  current = null
  done.resolve(value)
  emit()
  pump()
}

// Fechar sem escolher (✕, Esc, clique fora) vale como "não" / cancelar.
export function dismissAsk(id) {
  if (!current || current.id !== id) return
  settleAsk(id, current.kind === 'prompt' ? null : false)
}

let seq = 0

function ask(spec, native) {
  if (listeners.size === 0) return Promise.resolve(native())
  return new Promise((resolve) => {
    seq += 1
    queue.push({ ...spec, id: seq, resolve })
    pump()
  })
}

/** Como window.confirm: resolve true só quando a pessoa confirma. */
export function confirmDialog(message, { title = 'Confirmar', confirmLabel = 'Confirmar', cancelLabel = 'Cancelar', danger = false } = {}) {
  const text = String(message ?? '')
  return ask(
    { kind: 'confirm', message: text, title, confirmLabel, cancelLabel, danger },
    () => (typeof window !== 'undefined' && typeof window.confirm === 'function' ? Boolean(window.confirm(text)) : false),
  )
}

/** Como window.prompt: resolve o texto digitado (pode ser vazio) ou null ao cancelar. */
export function promptDialog(message, initial = '', { title = 'Responder', confirmLabel = 'OK', cancelLabel = 'Cancelar', maxLength, multiline = false } = {}) {
  const text = String(message ?? '')
  const start = String(initial ?? '')
  return ask(
    { kind: 'prompt', message: text, initial: start, title, confirmLabel, cancelLabel, maxLength, multiline },
    () => (typeof window !== 'undefined' && typeof window.prompt === 'function' ? window.prompt(text, start) : null),
  )
}
