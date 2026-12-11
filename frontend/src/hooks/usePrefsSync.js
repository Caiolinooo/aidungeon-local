import { useEffect, useRef } from 'react'

import { getPrefs, putPrefs } from '../api/community.js'
import { getToken } from '../auth.js'
import { hydrate, samePrefs, toServerPrefs } from '../prefsSync.js'

const TOKEN_POLL_MS = 3000
const PUSH_DELAY_MS = 800

// Tema e preferências de leitura entre aparelhos. Ao entrar (ou ao abrir já
// logado) lê as da conta no servidor e aplica; cada mudança sobe com um
// pequeno atraso. Sem rede nada quebra: o localStorage segue valendo.
export function usePrefsSync({ theme, readerPrefs, applyTheme, applyReaderPrefs }) {
  const latest = useRef({ theme, readerPrefs })
  latest.current = { theme, readerPrefs }
  const session = useRef('')     // token para o qual já hidratamos
  const synced = useRef(null)    // último conjunto igual ao do servidor
  const timer = useRef(null)

  useEffect(() => {
    let alive = true
    const check = () => {
      const token = getToken() || ''
      if (token === session.current) return
      session.current = token
      synced.current = null
      if (!token) return
      getPrefs()
        .then((remote) => {
          if (!alive || session.current !== token) return
          const local = { theme: latest.current.theme, reader: latest.current.readerPrefs }
          const next = hydrate(local, remote?.prefs || {})
          if (next.changedLocal) {
            if (next.theme !== local.theme) applyTheme(next.theme)
            applyReaderPrefs(next.reader)
          }
          const body = toServerPrefs(next.theme, next.reader)
          synced.current = next.needsPush ? null : body
          if (next.needsPush) putPrefs(body).then(() => { synced.current = body }).catch(() => {})
        })
        .catch(() => { session.current = '' }) // tenta de novo na próxima volta
    }
    check()
    const poll = setInterval(check, TOKEN_POLL_MS)
    return () => {
      alive = false
      clearInterval(poll)
    }
  }, [applyTheme, applyReaderPrefs])

  useEffect(() => {
    if (!session.current || synced.current === null) return undefined
    const body = toServerPrefs(theme, readerPrefs)
    if (samePrefs(body, synced.current)) return undefined
    clearTimeout(timer.current)
    timer.current = setTimeout(() => {
      putPrefs(body).then(() => { synced.current = body }).catch(() => {})
    }, PUSH_DELAY_MS)
    return () => clearTimeout(timer.current)
  }, [theme, readerPrefs])
}
