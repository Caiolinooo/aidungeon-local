// Botões de ouvir de cada fala de um trecho da cena (Play → Cena). As falas
// vêm de `spokenLines` (streamSpeech.js): durante o turno, entram uma a uma
// conforme fecham no texto que chega; depois dele, são as do quadro narrado.
export default function SpeechLineChips({ lines, activeKey = '', state = 'idle', onPlay, onStop }) {
  if (!Array.isArray(lines) || lines.length === 0) return null
  return (
    <div className="vn-lines" role="group" aria-label="Falas deste trecho">
      {lines.map((line) => {
        const active = state !== 'idle' && activeKey === line.key
        return (
          <button
            key={line.key}
            type="button"
            className={active ? 'vn-btn vn-line is-on' : 'vn-btn vn-line'}
            aria-pressed={active}
            aria-label={`${active ? 'Parar a fala' : 'Ouvir a fala'}: ${line.label}`}
            title={line.text}
            onClick={() => (active ? onStop?.() : onPlay?.(line))}
          >
            <span aria-hidden="true">{active ? (state === 'loading' ? '…' : '■') : '▶'}</span>
            <span className="vn-line-text">{line.label}</span>
          </button>
        )
      })}
    </div>
  )
}
