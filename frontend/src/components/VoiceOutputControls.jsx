import { useEffect, useId, useRef, useState } from 'react'
import { saveVoiceOutput } from '../api/voiceOutput.js'
import {
  SPEED_MAX, SPEED_MIN, VOLUME_MAX, VOLUME_MIN,
  ensureVoiceOutputLoaded, getVoiceOutput, onVoiceOutput, setVoiceOutput,
  speedLabel, voiceOutputBody, volumeLabel,
} from '../voiceOutput.js'

// Preferência de voz deste jogador, viva: muda na hora em qualquer tela.
export function useVoiceOutput() {
  const [prefs, setPrefs] = useState(getVoiceOutput)
  useEffect(() => {
    const off = onVoiceOutput(setPrefs)
    ensureVoiceOutputLoaded().then(setPrefs)
    return off
  }, [])
  return prefs
}

// Velocidade e volume da voz. Vale na hora (inclusive na fala que está
// tocando, no caso do volume) e grava no servidor pouco depois do último
// ajuste.
export default function VoiceOutputControls({ compact = false }) {
  const prefs = useVoiceOutput()
  const [error, setError] = useState('')
  const timer = useRef(null)
  const speedId = useId()
  const volumeId = useId()

  useEffect(() => () => {
    // Fechou antes do atraso: grava o último valor.
    if (timer.current) {
      clearTimeout(timer.current)
      saveVoiceOutput(voiceOutputBody(getVoiceOutput())).catch(() => {})
    }
  }, [])

  const change = (patch) => {
    const next = setVoiceOutput(patch)
    setError('')
    clearTimeout(timer.current)
    timer.current = setTimeout(() => {
      timer.current = null
      saveVoiceOutput(voiceOutputBody(next)).catch(() => {
        setError('Não deu para gravar agora. O ajuste vale só neste aparelho.')
      })
    }, 500)
  }

  const label = 'text-xs font-semibold uppercase tracking-wider text-muted'
  const range = 'w-full accent-accent-500 h-1.5 bg-elevated rounded-lg appearance-none cursor-pointer'
  return (
    <div className={compact ? 'space-y-3' : 'space-y-4'}>
      <div>
        <div className="mb-2 flex items-center justify-between">
          <label htmlFor={speedId} className={label}>Velocidade da voz</label>
          <span className="text-xs font-mono font-medium text-accent-pri">{speedLabel(prefs.speed)}</span>
        </div>
        <input
          id={speedId}
          type="range"
          min={SPEED_MIN}
          max={SPEED_MAX}
          step="0.05"
          value={prefs.speed}
          onChange={(e) => change({ speed: Number(e.target.value) })}
          className={range}
        />
        {!compact && (
          <p className="mt-1.5 text-[11px] text-muted">
            O tom da voz não muda. Vale a partir da próxima fala.
          </p>
        )}
      </div>
      <div>
        <div className="mb-2 flex items-center justify-between">
          <label htmlFor={volumeId} className={label}>Volume da voz</label>
          <span className="text-xs font-mono font-medium text-accent-pri">{volumeLabel(prefs.volume)}</span>
        </div>
        <input
          id={volumeId}
          type="range"
          min={VOLUME_MIN}
          max={VOLUME_MAX}
          step="0.05"
          value={prefs.volume}
          onChange={(e) => change({ volume: Number(e.target.value) })}
          className={range}
        />
      </div>
      {(prefs.speed !== 1 || prefs.volume !== 1) && (
        <button
          type="button"
          onClick={() => change({ speed: 1, volume: 1 })}
          className="text-xs text-secondary underline underline-offset-2 hover:text-primary"
        >
          Voltar ao normal
        </button>
      )}
      {error && <p role="alert" className="text-xs text-danger-300">{error}</p>}
    </div>
  )
}
