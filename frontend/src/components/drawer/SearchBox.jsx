// Caixa de busca dos painéis do Diário (mesma cara da busca de NPCs).
export default function SearchBox({ value, onChange, placeholder, label }) {
  return (
    <input
      type="search"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      aria-label={label || placeholder}
      className="w-full rounded-xl border border-subtle bg-surface px-3 py-1.5 text-xs text-primary placeholder-muted outline-none transition focus:border-accent-pri"
    />
  )
}
