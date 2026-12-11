import { previewSections, previewTitle } from './modContents.js'

const TONES = {
  add: 'text-emerald-300',
  change: 'text-zinc-200',
  remove: 'text-red-300',
  warn: 'text-amber-300',
}

/**
 * O que o mod entra, muda e tira, antes de aplicar: cards, linhas do mundo e
 * ajustes do mundo (chave de um objeto, texto do narrador). `preview` vem de /mods/preview.
 */
export default function ModPreview({ preview, busy, confirmLabel = 'Aplicar', onConfirm, onCancel }) {
  const sections = previewSections(preview)
  return (
    <div className="rounded-lg border border-emerald-800 bg-zinc-950/60 p-3" data-testid="mod-preview" role="region" aria-label="Prévia do mod">
      <h4 className="text-sm font-semibold text-zinc-100">{previewTitle(preview)}</h4>
      {sections.length === 0 && (
        <p className="mt-1 text-xs text-zinc-400">
          {preview?.already_applied ? 'Nada muda: esta versão já está aqui.' : 'Não altera nada que já existe aqui.'}
        </p>
      )}
      <div className="mt-2 flex max-h-64 flex-col gap-2 overflow-y-auto">
        {sections.map((section) => (
          <div key={section.key}>
            <div className={`text-xs font-semibold uppercase tracking-wide ${TONES[section.tone]}`}>{section.title}</div>
            <ul className="mt-0.5 flex flex-col gap-0.5">
              {section.lines.map((line, index) => (
                <li key={`${section.key}-${index}`} className="break-words text-xs text-zinc-300">{line}</li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <button type="button" disabled={busy} onClick={onCancel}
          className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:border-zinc-500 disabled:opacity-50">
          Cancelar
        </button>
        {!preview?.already_applied && (
          <button type="button" disabled={busy} onClick={onConfirm}
            className="rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-600 disabled:opacity-50">
            {confirmLabel}
          </button>
        )}
      </div>
    </div>
  )
}
