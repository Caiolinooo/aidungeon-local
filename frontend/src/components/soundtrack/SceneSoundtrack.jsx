// Trilha na tela principal do jogo: o mesmo controle da leitura cinematográfica
// (SoundtrackControl), com o tema escolhido pela cena — combate, lugar perigoso,
// estalagem, estrada. A regra fica em sceneTheme.js; aqui só se grava a
// preferência e se remonta o controle para ele tocar o tema novo.
// Quem troca a música no painel fica com a própria escolha.
import { useCallback, useEffect, useState } from 'react'
import SoundtrackControl from './SoundtrackControl.jsx'
import { DEFAULT_THEME, THEMES } from './soundtrackMusic.js'
import { loadPrefs, savePrefs } from './soundtrackStore.js'
import { loadAuto, resolveSceneTheme, saveAuto, themeForScene } from './sceneTheme.js'
import './SceneSoundtrack.css'

const THEME_IDS = THEMES.map((theme) => theme.id)

// Aplica o tema da cena à preferência da campanha. Devolve:
//   version     — muda quando o controle precisa reler a preferência
//   manual      — o jogador escolheu a música; a cena não mexe
//   noteChange  — chamar quando o painel muda algo (detecta a escolha manual)
//   followScene — volta a seguir a cena
export function useSceneTheme(campaignId, { hud = null, scene = null } = {}) {
  const desired = themeForScene({ hud, scene }, THEME_IDS)
  const [version, setVersion] = useState(0)
  const [manual, setManual] = useState(() => loadAuto(campaignId).manual)

  const apply = useCallback((wanted) => {
    if (!campaignId) return
    const prefs = loadPrefs(campaignId)
    const before = loadAuto(campaignId)
    const next = resolveSceneTheme({ prefs, auto: before, desired: wanted, defaultTheme: DEFAULT_THEME })
    if (next.auto.applied !== before.applied || next.auto.manual !== before.manual) {
      saveAuto(campaignId, next.auto)
    }
    setManual(next.auto.manual)
    if (next.theme) {
      savePrefs(campaignId, { ...prefs, theme: next.theme })
      setVersion((value) => value + 1)
    }
  }, [campaignId])

  useEffect(() => {
    apply(desired)
  }, [apply, desired])

  const noteChange = useCallback(() => apply(''), [apply])
  const followScene = useCallback(() => {
    if (!campaignId) return
    saveAuto(campaignId, { applied: loadPrefs(campaignId).theme, manual: false })
    apply(desired)
  }, [apply, campaignId, desired])

  return { version, manual, noteChange, followScene }
}

export default function SceneSoundtrack({ campaignId, version = 0, onUserChange }) {
  if (!campaignId) return null
  return (
    <div
      className="scene-st"
      // O <select> de música do painel avisa aqui (o evento sobe depois de salvo).
      onChange={(event) => {
        if (event.target?.tagName === 'SELECT') onUserChange?.()
      }}
    >
      <SoundtrackControl key={`${campaignId}:${version}`} campaignId={campaignId} />
    </div>
  )
}
