// Avisos do sino para a aba inteira. Vários sinos podem estar montados (o da
// página, o do menu da partida, o ponto no botão do menu): todos leem daqui e
// a aba faz UMA leitura do servidor por minuto, não uma por sino.
//
// Puro: quem cria passa `fetchList`, os relógios e o aviso de "aba visível".

export const POLL_MS = 60000
const EMPTY = Object.freeze({ unread: 0, items: [], loaded: false })

export function createNotificationsStore({
  fetchList,
  pollMs = POLL_MS,
  setTimer = (fn, ms) => setInterval(fn, ms),
  clearTimer = (id) => clearInterval(id),
  isHidden = () => false,
  onVisible = () => () => {},
} = {}) {
  let state = EMPTY
  let timer = null
  let stopVisible = null
  let inflight = null
  let epoch = 0 // muda quando o último sino sai: resposta atrasada é descartada
  const listeners = new Set()

  const set = (next) => {
    state = next
    for (const fn of [...listeners]) fn()
  }

  function refresh() {
    if (inflight) return inflight
    const mine = epoch
    inflight = Promise.resolve()
      .then(() => fetchList())
      .then((data) => {
        if (mine !== epoch) return
        set({
          unread: Math.max(0, Number(data?.unread) || 0),
          items: Array.isArray(data?.items) ? data.items : [],
          loaded: true,
        })
      })
      .catch(() => {}) // sem rede o sino fica como estava
      .finally(() => { inflight = null })
    return inflight
  }

  function start() {
    refresh()
    timer = setTimer(() => { if (!isHidden()) refresh() }, pollMs)
    // Voltou para a aba: lê na hora em vez de esperar o minuto.
    stopVisible = onVisible(() => refresh())
  }

  function stop() {
    clearTimer(timer)
    timer = null
    if (stopVisible) stopVisible()
    stopVisible = null
    // Sem sino na tela (login, link público): a próxima conta começa do zero.
    epoch += 1
    inflight = null
    state = EMPTY
  }

  function subscribe(fn) {
    listeners.add(fn)
    if (listeners.size === 1) start()
    return () => {
      listeners.delete(fn)
      if (listeners.size === 0) stop()
    }
  }

  // Marca como lido já na tela; o servidor confirma na leitura seguinte.
  function markReadLocal(ids) {
    const wanted = ids ? new Set(ids) : null
    const now = new Date().toISOString()
    let changed = 0
    const items = state.items.map((item) => {
      if (item.read_at || (wanted && !wanted.has(item.id))) return item
      changed += 1
      return { ...item, read_at: now }
    })
    if (!changed && (wanted || state.unread === 0)) return
    set({ ...state, items, unread: wanted ? Math.max(0, state.unread - changed) : 0 })
  }

  return {
    subscribe,
    getSnapshot: () => state,
    refresh,
    markReadLocal,
    polling: () => timer !== null,
  }
}

// Sino flutuante da moldura: some quando a página rola para baixo e volta no
// topo, como se fizesse parte do cabeçalho. Só a rolagem da página conta (um
// painel pequeno rolando dentro dela não esconde o sino).
export function floatingBellHidden({ scrollTop, clientHeight, viewportHeight }, current = false) {
  const tall = Number(clientHeight) >= Number(viewportHeight) * 0.5
  if (!tall) return current
  return Number(scrollTop) > 24
}
