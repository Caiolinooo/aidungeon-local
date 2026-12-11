import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { getMyAchievements, getProfile, setFollow } from '../api/community.js'
import CatalogCard from '../components/catalog/CatalogCard.jsx'
import { plural, publicationPath } from '../components/catalog/catalogView.js'
import NotificationBell from '../components/NotificationBell.jsx'
import { useToast } from '../components/Toast.jsx'
import { fmtDate } from '../utils.js'

// /u/:name — perfil público de uma conta deste servidor: o que ela publicou,
// os destaques fixados e, no próprio perfil, as conquistas (se o servidor as tiver).
export default function Profile() {
  const { name = '' } = useParams()
  const navigate = useNavigate()
  const toast = useToast()
  const [profile, setProfile] = useState(null)
  const [missing, setMissing] = useState(false)
  const [achievements, setAchievements] = useState([])
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    const next = await getProfile(name)
    setProfile(next)
    if (next.is_me) setAchievements(await getMyAchievements())
  }, [name])

  useEffect(() => {
    setProfile(null)
    setMissing(false)
    setAchievements([])
    load().catch((error) => {
      if (error.status === 404) setMissing(true)
      else toast(error.message)
    })
  }, [load, toast])

  const toggleFollow = async () => {
    setBusy(true)
    try {
      const result = await setFollow(profile.username, !profile.following)
      setProfile((current) => ({ ...current, following: result.following, followers: result.followers }))
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }

  const open = (item) => navigate(publicationPath(item.id))

  if (missing) {
    return (
      <main className="mx-auto flex h-full max-w-sm flex-col justify-center gap-3 px-4 text-center">
        <h1 className="text-xl font-semibold text-primary">Conta não encontrada</h1>
        <p className="text-sm text-muted">Não existe «{name}» neste servidor.</p>
        <Link to="/catalog" className="text-sm text-accent-pri underline">Voltar ao catálogo</Link>
      </main>
    )
  }
  if (!profile) {
    return <div className="flex h-full items-center justify-center text-sm text-secondary">Carregando perfil…</div>
  }
  const others = profile.publications.filter((item) => !item.pinned)
  return (
    <div className="mx-auto flex h-full max-w-5xl flex-col gap-6 overflow-y-auto px-4 py-8 text-zinc-100" data-testid="profile">
      <div className="flex items-start justify-between gap-3">
        <Link to="/catalog" className="text-sm text-emerald-400 hover:underline">← Catálogo</Link>
        <NotificationBell />
      </div>
      <header className="flex flex-wrap items-center gap-4 rounded-xl border border-zinc-800 bg-zinc-900 p-4">
        <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full bg-zinc-800 text-2xl font-bold text-emerald-300" aria-hidden="true">
          {profile.username.slice(0, 1).toUpperCase()}
        </div>
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-2xl font-bold">{profile.username}</h1>
          <p className="text-sm text-zinc-400">
            {plural(profile.publications.length, 'publicação', 'publicações')} · {plural(profile.followers, 'seguidor', 'seguidores')}
            {' · '}seguindo {profile.following_count}
          </p>
          <p className="text-xs text-zinc-500">
            {plural(profile.plays_received, 'partida', 'partidas')} e {plural(profile.likes_received, 'curtida', 'curtidas')} nos mundos publicados
            {profile.member_since ? ` · no servidor desde ${fmtDate(profile.member_since)}` : ''}
          </p>
        </div>
        {profile.is_me ? (
          <Link to="/users" className="w-full rounded-lg border border-zinc-700 px-4 py-2 text-center text-sm text-zinc-200 hover:bg-zinc-800 sm:w-auto">Conta e senha</Link>
        ) : (
          <button
            type="button"
            data-testid="profile-follow"
            disabled={busy}
            onClick={toggleFollow}
            className={`w-full rounded-lg px-4 py-2 text-sm font-semibold disabled:opacity-50 sm:w-auto ${
              profile.following ? 'border border-zinc-700 text-zinc-200 hover:bg-zinc-800' : 'bg-emerald-700 text-white hover:bg-emerald-600'
            }`}
          >
            {profile.following ? 'Seguindo ✓' : 'Seguir'}
          </button>
        )}
      </header>

      {profile.pinned.length > 0 && (
        <section data-testid="profile-pinned">
          <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-zinc-500">Destaques</h2>
          <ul className="grid gap-3 sm:grid-cols-2">
            {profile.pinned.map((item) => (
              <li key={item.id} className="min-w-0"><CatalogCard item={item} onOpen={open} /></li>
            ))}
          </ul>
        </section>
      )}

      {achievements.length > 0 && (
        <section data-testid="profile-achievements">
          <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-zinc-500">Conquistas</h2>
          <ul className="flex flex-wrap gap-2">
            {achievements.map((row, index) => (
              <li
                key={row.id || row.key || index}
                title={row.description || ''}
                className={`rounded-full border px-3 py-1 text-xs ${
                  row.unlocked === false || row.earned === false ? 'border-zinc-800 text-zinc-600' : 'border-emerald-800 text-emerald-300'
                }`}
              >
                {row.title || row.name || row.id || 'Conquista'}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section>
        <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-zinc-500">
          {profile.is_me ? 'Minhas publicações' : 'Publicações'}
        </h2>
        {profile.publications.length === 0 ? (
          <p className="text-sm text-zinc-500">
            {profile.is_me ? 'Você ainda não publicou nada. Publique um cenário ou uma aventura pelo catálogo.' : 'Nada publicado ainda.'}
          </p>
        ) : others.length === 0 ? (
          <p className="text-sm text-zinc-500">Tudo o que foi publicado está nos destaques.</p>
        ) : (
          <ul className="grid gap-3 sm:grid-cols-2">
            {others.map((item) => (
              <li key={item.id} className="min-w-0"><CatalogCard item={item} onOpen={open} /></li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
