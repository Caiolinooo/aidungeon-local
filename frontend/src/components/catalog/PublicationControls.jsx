import { RATINGS, VISIBILITIES } from './catalogView.js'

const inputCls =
  'w-full rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-emerald-600'
const fieldCls = 'flex flex-col gap-1.5 text-xs font-semibold uppercase tracking-wider text-muted'
const hintCls = 'font-normal normal-case tracking-normal text-muted'
const checkCls = 'flex min-h-11 cursor-pointer items-center gap-2.5 sm:min-h-9'

// Controles do autor: estado, visibilidade, remix, classificação, texto longo
// e destaque no perfil. Controlado: `value` + `onChange(novoValor)`.
export default function PublicationControls({ value, onChange, showPinned = false, idPrefix = 'pub' }) {
  const set = (patch) => onChange({ ...value, ...patch })
  const visibility = VISIBILITIES.find((row) => row.value === value.visibility) || VISIBILITIES[0]
  return (
    <div className="flex flex-col gap-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className={fieldCls} htmlFor={`${idPrefix}-visibility`}>
          Quem vê
          <select
            id={`${idPrefix}-visibility`}
            data-testid="publication-visibility"
            value={value.visibility}
            onChange={(event) => set({ visibility: event.target.value })}
            className={`${inputCls} font-normal normal-case tracking-normal`}
          >
            {VISIBILITIES.map((row) => <option key={row.value} value={row.value}>{row.label}</option>)}
          </select>
          <span className={hintCls}>{visibility.hint}</span>
        </label>
        <label className={fieldCls} htmlFor={`${idPrefix}-rating`}>
          Classificação
          <select
            id={`${idPrefix}-rating`}
            data-testid="publication-rating"
            value={value.content_rating}
            onChange={(event) => set({ content_rating: event.target.value })}
            className={`${inputCls} font-normal normal-case tracking-normal`}
          >
            {RATINGS.map((row) => <option key={row.value} value={row.value}>{row.label}</option>)}
          </select>
          <span className={hintCls}>Aparece no cartão e no filtro do catálogo.</span>
        </label>
      </div>
      <div className="flex flex-col text-sm text-primary">
        <label className={checkCls}>
          <input
            type="checkbox"
            className="h-4 w-4 accent-accent-600"
            checked={value.status !== 'unpublished'}
            onChange={(event) => set({ status: event.target.checked ? 'published' : 'unpublished' })}
          />
          <span>Publicado <span className="text-xs text-muted">(desmarque para tirar do ar sem apagar)</span></span>
        </label>
        <label className={checkCls}>
          <input
            type="checkbox"
            className="h-4 w-4 accent-accent-600"
            checked={Boolean(value.remixable)}
            onChange={(event) => set({ remixable: event.target.checked })}
          />
          Permitir remix
        </label>
        {showPinned && (
          <label className={checkCls}>
            <input
              type="checkbox"
            className="h-4 w-4 accent-accent-600"
              checked={Boolean(value.pinned)}
              onChange={(event) => set({ pinned: event.target.checked })}
            />
            Fixar no meu perfil
          </label>
        )}
      </div>
      <label className={fieldCls} htmlFor={`${idPrefix}-long`}>
        Apresentação (opcional)
        <textarea
          id={`${idPrefix}-long`}
          rows={4}
          maxLength={8000}
          value={value.long_description}
          placeholder="Conte o que o jogador encontra, o tom e o que esperar."
          onChange={(event) => set({ long_description: event.target.value })}
          className={`${inputCls} resize-y font-normal normal-case tracking-normal`}
        />
      </label>
    </div>
  )
}

export function controlsFrom(pub = {}) {
  return {
    status: pub.status || 'published',
    visibility: pub.visibility || 'public',
    remixable: pub.remixable !== false,
    content_rating: pub.content_rating || 'livre',
    long_description: pub.long_description || '',
    pinned: Boolean(pub.pinned),
  }
}
