// Modo rápido do OmniVoice: o servidor de voz da VM aceita "omnivoice-fast"
// (12 passos em vez de 16). Gera ~30% mais rápido, mas no teste perdeu 4 de 99
// palavras contra 1 de 99. Só aparece quando o modelo de voz é o OmniVoice.
export function isOmniVoice(model) {
  return /^omnivoice(-fast)?$/.test(String(model || '').trim())
}

export default function FastVoiceToggle({ model, onChange, className = '' }) {
  if (!isOmniVoice(model)) return null
  const fast = String(model).trim() === 'omnivoice-fast'
  return (
    <label className={`flex min-h-10 cursor-pointer items-start gap-2 text-sm ${className}`}>
      <input
        type="checkbox"
        className="mt-1"
        checked={fast}
        onChange={(event) => onChange(event.target.checked ? 'omnivoice-fast' : 'omnivoice')}
      />
      <span>
        Modo rápido
        <span className="block text-xs text-muted">
          A voz começa e corre mais rápido, mas pode pular uma palavra de vez em quando.
        </span>
      </span>
    </label>
  )
}
