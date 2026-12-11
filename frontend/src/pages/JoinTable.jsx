import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { joinByCode, previewInvite } from '../api/coop.js'
import { listHeroes } from '../api/heroes.js'
import HeroChoice from '../components/HeroChoice.jsx'
import { inviteLine, joinNotice, needsHeroChoice } from '../components/heroView.js'
import { useToast } from '../components/Toast.jsx'

// Entrada por convite local: /entrar/CODIGO (ou digitando o código).
// Quem tem heróis salvos escolhe entre um deles e um personagem novo antes de
// entrar; quem não tem entra direto e o Play pede a ficha se ainda não houver.
export default function JoinTable() {
  const { code: fromUrl = '' } = useParams()
  const navigate = useNavigate()
  const toast = useToast()
  const [code, setCode] = useState(fromUrl)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  // Convite conferido, esperando a escolha: { code, preview, heroes }.
  const [choice, setChoice] = useState(null)
  const [heroId, setHeroId] = useState('')

  const enter = async (clean, hero = '') => {
    setBusy(true)
    setError('')
    try {
      const res = await joinByCode(clean, hero)
      const note = joinNotice(res)
      if (note) toast(note, res.hero?.applied ? 'success' : undefined)
      navigate(`/play/${res.adventure_id}`, { replace: true })
    } catch (e) {
      setError(e?.message || 'Não foi possível entrar na mesa')
      setBusy(false)
    }
  }

  // Confere o convite; só para na escolha quando há herói salvo que caiba na mesa.
  const check = async (value) => {
    const clean = String(value || '').trim()
    if (!clean || busy) return
    setBusy(true)
    setError('')
    let preview = null
    let heroes = []
    try {
      [preview, heroes] = await Promise.all([previewInvite(clean), listHeroes().catch(() => [])])
    } catch (e) {
      setError(e?.message || 'Não foi possível entrar na mesa')
      setBusy(false)
      return
    }
    if (needsHeroChoice(preview, heroes)) {
      setHeroId('')
      setChoice({ code: clean, preview, heroes })
      setBusy(false)
      return
    }
    await enter(clean)
  }

  useEffect(() => {
    if (fromUrl) check(fromUrl)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromUrl])

  if (choice) {
    return (
      <main className="mx-auto flex min-h-[60vh] w-full max-w-md flex-col justify-center gap-4 px-4 py-10">
        <div>
          <h1 className="break-words text-xl font-semibold text-primary">Entrar em «{choice.preview.title || 'Mesa'}»</h1>
          <p className="text-sm text-muted">{inviteLine(choice.preview)}</p>
        </div>
        <HeroChoice
          heroes={choice.heroes}
          value={heroId}
          onChange={setHeroId}
          carry={Boolean(choice.preview.hero_carry)}
          disabled={busy}
        />
        {error && <p role="alert" className="text-sm text-danger-300">{error}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => { setChoice(null); setError('') }}
            className="min-h-11 rounded-md border border-subtle px-4 text-sm text-secondary hover:bg-elevated disabled:opacity-50"
          >
            Voltar
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => enter(choice.code, heroId)}
            className="min-h-11 rounded-md bg-accent-pri px-4 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
          >
            {busy ? 'Entrando…' : 'Entrar na mesa'}
          </button>
        </div>
      </main>
    )
  }

  return (
    <main className="mx-auto flex min-h-[60vh] max-w-sm flex-col justify-center gap-4 px-4 py-10">
      <h1 className="text-xl font-semibold text-primary">Entrar numa mesa</h1>
      <p className="text-sm text-muted">
        Digite o código que o dono da mesa passou. Depois você cria seu personagem ou entra com um dos seus heróis salvos.
      </p>
      <form
        className="flex gap-2"
        onSubmit={(e) => { e.preventDefault(); check(code) }}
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
