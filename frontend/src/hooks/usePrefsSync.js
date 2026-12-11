import { useEffect, useRef } from 'react'

import { getPrefs, putPrefs } from '../api/community.js'
import { fetchVoiceOutput } from '../api/voiceOutput.js'
import { AUTH_EVENT, TOKEN_KEY, getToken } from '../auth.js'
import {
  applyRemote, hydrate, samePrefs, shouldPull, storageChange, toServerPrefs,
} from '../prefsSync.js'
import { onVoiceOutput, setVoiceOutput } from '../voiceOutput.js'

// Rede de segurança lenta: os eventos abaixo cobrem o caso comum.
const FALLBACK_MS = 5 * 60 * 1000
const PUSH_DELAY_MS = 800
const VOICE_QUIET_MS = 5000

// Tema, leitura e voz entre abas e aparelhos, sem relógio rápido:
// - entrar e sair: evento `aidl:auth` (esta aba) e `storage` (as outras);
// - outra aba deste navegador mudou algo: evento `storage`, aplicado na hora;
// - outro aparelho mudou algo: relê a conta ao voltar para a aba (foco ou
//   aba visível) e, por garantia, a cada 5 minutos.
// Cada mudança daqui sobe com um pequeno atraso. Sem rede nada quebra: o
// localStorage segue valendo.
export function usePrefsSync({ theme, readerPrefs, applyTheme, applyReaderPrefs }) {
  const latest = useRef({ theme, readerPrefs })
  latest.current = { theme, readerPrefs }
  const session = useRef('')     // token para o qual já hidratamos
  const synced = useRef(null)    // último conjunto igual ao do servidor
  const stamp = useRef(null)     // updated_at da última leitura ou gravação
  const lastPull = useRef(0)
  const voiceTouched = useRef(0) // última mexida local na voz
  const timer = useRef(null)
  const pushing = useRef(false)

  useEffect(() => {
    let alive = true
    const local = () => ({ theme: latest.current.theme, reader: latest.current.readerPrefs })

    const check = () => {
      const token = getToken() || ''
      if (token === session.current) return
      session.current = token
      synced.current = null
      stamp.current = null
      if (!token) return
      lastPull.current = Date.now()
      getPrefs()
        .then((remote) => {
          if (!alive || session.current !== token) return
          const mine = local()
          const next = hydrate(mine, remote?.prefs || {})
          if (next.changedLocal) {
            if (next.theme !== mine.theme) applyTheme(next.theme)
            applyReaderPrefs(next.reader)
          }
          const body = toServerPrefs(next.theme, next.reader)
          stamp.current = remote?.updated_at || null
          synced.current = next.needsPush ? null : body
          if (next.needsPush) {
            putPrefs(body)
              .then((saved) => { synced.current = body; stamp.current = saved?.updated_at || stamp.current })
              .catch(() => {})
          }
        })
        .catch(() => { session.current = '' }) // tenta de novo no próximo evento
    }

    // Outro aparelho: relê a conta e aplica só o que mudou desde a última vez.
    const pull = () => {
      const token = session.current
      const pending = timer.current !== null || pushing.current || synced.current === null
      if (!shouldPull({ session: token, pending, hidden: document.hidden, now: Date.now(), lastPull: lastPull.current })) return
      lastPull.current = Date.now()
      getPrefs()
        .then((remote) => {
          if (!alive || session.current !== token || timer.current !== null || pushing.current) return
          const next = applyRemote(local(), remote, stamp.current)
          stamp.current = next.stamp
          if (!next.changed) return
          synced.current = toServerPrefs(next.theme, next.reader)
          if (next.theme !== latest.current.theme) applyTheme(next.theme)
          applyReaderPrefs(next.reader)
        })
        .catch(() => {})
      if (Date.now() - voiceTouched.current > VOICE_QUIET_MS) {
        const before = voiceTouched.current
        fetchVoiceOutput()
          .then((voice) => {
            if (!alive || session.current !== token || voiceTouched.current !== before) return
            setVoiceOutput(voice)
            voiceTouched.current = before // veio do servidor, não do jogador
          })
          .catch(() => {})
      }
    }

    const onStorage = (event) => {
      const change = storageChange(event, local(), TOKEN_KEY)
      if (!change) return
      if (change.kind === 'session') {
        check()
      } else if (change.kind === 'theme') {
        // A aba que mudou é quem manda ao servidor: aqui é só aplicar.
        if (synced.current) synced.current = toServerPrefs(change.theme, latest.current.readerPrefs)
        applyTheme(change.theme)
      } else if (change.kind === 'reader') {
        if (synced.current) synced.current = toServerPrefs(latest.current.theme, change.reader)
        applyReaderPrefs(change.reader)
      } else if (change.kind === 'voice') {
        const before = voiceTouched.current
        setVoiceOutput(change.voice)
        voiceTouched.current = before
      }
    }
    const onWake = () => { check(); pull() }
    const onVisible = () => { if (!document.hidden) onWake() }

    check()
    const offVoice = onVoiceOutput(() => { voiceTouched.current = Date.now() })
    window.addEventListener(AUTH_EVENT, check)
    window.addEventListener('storage', onStorage)
    window.addEventListener('focus', onWake)
    document.addEventListener('visibilitychange', onVisible)
    const fallback = setInterval(onWake, FALLBACK_MS)
    return () => {
      alive = false
      offVoice()
      window.removeEventListener(AUTH_EVENT, check)
      window.removeEventListener('storage', onStorage)
      window.removeEventListener('focus', onWake)
      document.removeEventListener('visibilitychange', onVisible)
      clearInterval(fallback)
    }
  }, [applyTheme, applyReaderPrefs])

  useEffect(() => {
    if (!session.current || synced.current === null) return undefined
    const body = toServerPrefs(theme, readerPrefs)
    if (samePrefs(body, synced.current)) return undefined
    clearTimeout(timer.current)
    timer.current = setTimeout(() => {
      timer.current = null
      pushing.current = true
      putPrefs(body)
        .then((saved) => { synced.current = body; stamp.current = saved?.updated_at || stamp.current })
        .catch(() => {})
        .finally(() => { pushing.current = false })
    }, PUSH_DELAY_MS)
    return () => { clearTimeout(timer.current); timer.current = null }
  }, [theme, readerPrefs])
}
