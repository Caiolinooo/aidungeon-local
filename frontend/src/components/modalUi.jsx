// Peças comuns dos diálogos, para todos terem a mesma cara: rótulo de campo em
// maiúsculas, botões do rodapé (principal dourado à direita, cancelar em
// contorno, destrutivo em contorno vermelho), chave liga/desliga e estado vazio.

export const labelCls = 'block text-xs font-semibold uppercase tracking-wider text-muted'
export const hintCls = 'text-xs text-muted'
export const inputCls =
  'w-full rounded-lg border border-subtle bg-surface px-3 py-2 text-sm text-primary outline-none transition placeholder:text-muted/70 focus:border-accent-pri disabled:opacity-60'

const btnBase =
  'inline-flex min-h-11 shrink-0 items-center justify-center gap-2 rounded-lg px-4 text-sm transition disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-10'
export const btnPrimary = `${btnBase} bg-accent-pri font-semibold text-canvas hover:bg-accent-hov`
export const btnSecondary = `${btnBase} border border-subtle font-medium text-secondary hover:bg-surface hover:text-primary`
export const btnDanger = `${btnBase} border border-red-700/70 font-medium text-red-300 hover:bg-red-950/40`
// Ação pequena dentro de uma linha de lista (copiar, abrir, instalar).
export const btnRow =
  'inline-flex min-h-9 shrink-0 items-center justify-center gap-1.5 rounded-lg border border-subtle px-3 text-xs font-medium text-secondary transition hover:bg-surface hover:text-primary disabled:cursor-not-allowed disabled:opacity-40'
export const btnRowDanger =
  'inline-flex min-h-9 shrink-0 items-center justify-center gap-1.5 rounded-lg border border-red-700/60 px-3 text-xs font-medium text-red-300 transition hover:bg-red-950/40 disabled:cursor-not-allowed disabled:opacity-40'

// Fechar / atualizar no cabeçalho de painéis feitos à mão (gaveta, popovers):
// o mesmo botão do cabeçalho do Modal.
export const headerBtnCls =
  'inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-lg text-secondary transition hover:bg-elevated hover:text-primary disabled:opacity-40'
export const panelTitleCls = 'text-base font-semibold tracking-wide text-primary'
export const backdropCls = 'bg-black/60 backdrop-blur-sm animate-fade-in'

// Campo com rótulo visível. `as="div"` quando o conteúdo não é um controle só
// (grupo de botões, seletor composto); aí o rótulo não rouba o clique.
export function Field({ label, hint, action, as: Tag = 'label', className = '', children }) {
  return (
    <Tag className={`block ${className}`}>
      <span className="mb-1.5 flex items-center justify-between gap-2">
        <span className={labelCls}>{label}</span>
        {action}
      </span>
      {children}
      {hint && <span className={`mt-1 block ${hintCls}`}>{hint}</span>}
    </Tag>
  )
}

export function SectionTitle({ children, aside, className = '' }) {
  return (
    <div className={`mb-2 flex items-center justify-between gap-2 ${className}`}>
      <h3 className={labelCls}>{children}</h3>
      {aside}
    </div>
  )
}

// Chave liga/desliga com nome acessível; a área de toque é maior que o desenho.
export function Switch({ checked, onChange, label, disabled = false }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={Boolean(checked)}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange?.(!checked)}
      className="group inline-flex min-h-11 shrink-0 items-center disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-10"
    >
      <span className={`relative h-6 w-11 rounded-full transition-colors ${checked ? 'bg-accent-pri' : 'bg-zinc-700'}`}>
        <span
          className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow transition-transform ${
            checked ? 'translate-x-5' : 'translate-x-0'
          }`}
        />
      </span>
    </button>
  )
}

// Linha de ajuste: título, uma frase curta e o controle à direita.
export function SettingRow({ title, hint, children }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <div className="min-w-0">
        <div className="text-sm font-medium text-primary">{title}</div>
        {hint && <p className={`mt-0.5 ${hintCls}`}>{hint}</p>}
      </div>
      {children}
    </div>
  )
}

export function EmptyState({ icon: Icon, title, children, className = '' }) {
  return (
    <div role="status" className={`flex flex-col items-center gap-1.5 rounded-xl border border-dashed border-subtle px-4 py-6 text-center ${className}`}>
      {Icon && <Icon className="h-6 w-6 text-muted" aria-hidden="true" />}
      <p className="text-sm font-medium text-secondary">{title}</p>
      {children && <p className={hintCls}>{children}</p>}
    </div>
  )
}
