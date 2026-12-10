import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { joinByCode } from '../api/coop.js'

// Entrada por convite local: /entrar/CODIGO (ou digitando o código).
// Quem entra é levado à mesa; lá o Play pede a ficha se ainda não houver.
export default function JoinTable() {
  const { code: fromUrl = '' } = useParams()
  const navigate = useNavigate()
  const [code, setCode] = useState(fromUrl)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const join = async (value) => {
    const clean = String(value || '').trim()
    if (!clean || busy) return
    setBusy(true)
    setError('')
    try {
      const res = await joinByCode(clean)
      navigate(`/play/${res.adventure_id}`, { replace: true })
    } catch (e) {
      setError(e?.message || 'Não foi possível entrar na mesa')
      setBusy(false)
    }
  }

  useEffect(() => {
    if (fromUrl) join(fromUrl)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromUrl])

  return (
    <main className="mx-auto flex min-h-[60vh] max-w-sm flex-col justify-center gap-4 px-4 py-10">
      <h1 className="text-xl font-semibold text-primary">Entrar numa mesa</h1>
      <p className="text-sm text-muted">
        Digite o código que o dono da mesa passou. Depois você cria seu personagem.
      </p>
      <form
        className="flex gap-2"
        onSubmit={(e) => { e.preventDefault(); join(code) }}
      >
        <label className="sr-only" htmlFor="join-code">Código do convite</label>
        <input
          id="join-code"
          value={code}
          onChange={(e) => setCode(e.target.value.toUpperCase())}
          autoComplete="off"
          maxLength={16}
          className="min-w-0 flex-1 rounded-md border border-subtle bg-elevated px-3 py-2 font-mono tracking-widest text-primary"
          placeholder="ABCD2345"
        />
        <button
          type="submit"
          disabled={busy || !code.trim()}
          className="rounded-md border border-subtle bg-elevated px-3 py-2 text-sm text-primary disabled:opacity-50"
        >
          {busy ? 'Entrando…' : 'Entrar'}
        </button>
      </form>
      {error && <p role="alert" className="text-sm text-danger-300">{error}</p>}
      <Link to="/" className="text-sm text-muted underline">Voltar</Link>
    </main>
  )
}
