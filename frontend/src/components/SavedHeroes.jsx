import { useEffect, useState } from 'react'
import { Edit2, Trash2 } from 'lucide-react'

import { deleteHero, fetchHeroPortrait, updateHero } from '../api/heroes.js'
import { useNpcVoices } from '../hooks/useNpcVoices.js'
import { fallbackArt, initialOf } from '../pages/homeEntry.js'
import NpcVoicePreview from './drawer/NpcVoicePreview.jsx'
import { heroFacts, heroHasProgress, heroVoiceName, heroVoiceOptions } from './heroView.js'
import Modal from './Modal.jsx'
import { useToast } from './Toast.jsx'

const focusRing =
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-pri'
const field = `w-full rounded-lg border border-subtle bg-surface p-2.5 text-sm text-primary placeholder:text-muted ${focusRing}`

// Retrato do herói salvo: vem por fetch autenticado (o <img> não manda o Bearer).
export function HeroPortrait({ hero, className = '' }) {
  const [src, setSrc] = useState('')
  useEffect(() => {
    if (!hero?.has_portrait) return undefined
    let url = ''
    let alive = true
    fetchHeroPortrait(hero.id)
      .then((blob) => {
        if (!alive) return
        url = URL.createObjectURL(blob)
        setSrc(url)
      })
      .catch(() => {})
    return () => {
      alive = false
      if (url) URL.revokeObjectURL(url)
      setSrc('')
    }
  }, [hero?.id, hero?.has_portrait, hero?.updated_at])
  return (
    <div
      aria-hidden="true"
      className={`relative shrink-0 overflow-hidden rounded-xl border border-subtle ${className}`}
      style={src ? undefined : { background: fallbackArt(hero?.name) }}
    >
      {src ? (
        <img src={src} alt="" className="h-full w-full object-cover" />
      ) : (
        <span className="absolute inset-0 flex items-center justify-center font-prose text-2xl font-semibold text-white/70">
          {initialOf(hero?.name)}
        </span>
      )}
    </div>
  )
}

// "Meus heróis": personagens salvos da conta, independentes de qualquer save.
export default function MyHeroes({ heroes, onChanged }) {
  const toast = useToast()
  const [editing, setEditing] = useState(null)
  const [confirming, setConfirming] = useState('')
  const [busy, setBusy] = useState('')
  // As vozes são as da conta logada (presets do servidor e clonadas). Só busca
  // quando há o que mostrar: um herói com voz ou o editor aberto.
  const wantsVoices = Boolean(editing) || heroes.some((hero) => hero.voice)
  const { options: voiceOptions } = useNpcVoices(wantsVoices ? 'conta' : '')

  const remove = async (hero) => {
    setBusy(hero.id)
    try {
      await deleteHero(hero.id)
      setConfirming('')
      toast(`${hero.name} saiu dos seus heróis. As aventuras dele continuam.`, 'success')
      await onChanged?.()
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy('')
    }
  }

  return (
    <section aria-labelledby="home-heroes" className="flex flex-col gap-3">
      <div>
        <h2 id="home-heroes" className="font-prose text-xl font-semibold text-primary">Meus heróis</h2>
        <p className="text-sm text-secondary">Personagens salvos para levar a outros mundos.</p>
      </div>
      {heroes.length === 0 ? (
        <p className="rounded-2xl border border-dashed border-subtle bg-surface/60 p-4 text-sm text-muted">
          Nenhum herói salvo ainda. Na ficha do seu personagem, dentro de uma aventura, use “Salvar meu herói”.
        </p>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {heroes.map((hero) => (
            <li key={hero.id} className="flex flex-col gap-3 rounded-2xl border border-subtle bg-elevated p-3">
              <div className="flex min-w-0 items-start gap-3">
                <HeroPortrait hero={hero} className="h-16 w-16" />
                <div className="min-w-0">
                  <h3 className="truncate font-prose text-base font-semibold text-primary">{hero.name}</h3>
                  {heroFacts(hero) && <p className="truncate text-xs text-accent-pri">{heroFacts(hero)}</p>}
                  <p className="line-clamp-2 text-xs text-muted">{hero.background || 'Sem história escrita.'}</p>
                  {hero.voice && (
                    <p className="truncate text-xs text-secondary">Voz · {heroVoiceName(hero, voiceOptions)}</p>
                  )}
                </div>
              </div>
              {confirming === hero.id ? (
                <div className="flex flex-wrap items-center justify-end gap-2" role="group" aria-label={`Apagar ${hero.name}`}>
                  <span className="mr-auto text-xs text-red-300">Apagar este herói?</span>
                  <button
                    type="button"
                    onClick={() => setConfirming('')}
                    className={`min-h-11 rounded-lg border border-subtle px-3 text-xs text-secondary hover:bg-surface ${focusRing}`}
                  >
                    Cancelar
                  </button>
                  <button
                    type="button"
                    onClick={() => remove(hero)}
                    disabled={busy === hero.id}
                    className={`min-h-11 rounded-lg bg-red-700 px-3 text-xs font-semibold text-white hover:bg-red-600 disabled:opacity-50 ${focusRing}`}
                  >
                    {busy === hero.id ? 'Apagando…' : 'Apagar'}
                  </button>
                </div>
              ) : (
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setEditing(hero)}
                    aria-label={`Renomear ou editar ${hero.name}`}
                    className={`inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-subtle px-3 text-xs text-secondary hover:bg-surface hover:text-primary ${focusRing}`}
                  >
                    <Edit2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Editar
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirming(hero.id)}
                    aria-label={`Apagar ${hero.name}`}
                    className={`inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-subtle px-3 text-xs text-red-300 hover:bg-red-950/40 ${focusRing}`}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Apagar
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {editing && (
        <HeroEditModal
          hero={editing}
          voiceOptions={voiceOptions}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null)
            await onChanged?.()
          }}
        />
      )}
    </section>
  )
}

function HeroEditModal({ hero, voiceOptions = [], onClose, onSaved }) {
  const toast = useToast()
  const [name, setName] = useState(hero.name || '')
  const [classRole, setClassRole] = useState(hero.class || '')
  const [background, setBackground] = useState(hero.background || '')
  const [appearance, setAppearance] = useState(hero.appearance || '')
  const [voice, setVoice] = useState(hero.voice || '')
  const [forget, setForget] = useState(false)
  const [saving, setSaving] = useState(false)
  const hasProgress = heroHasProgress(hero)

  const save = async (event) => {
    event.preventDefault()
    if (!name.trim()) return
    setSaving(true)
    try {
      await updateHero(hero.id, {
        name: name.trim(), class_role: classRole, background, appearance,
        // Só vai quando mudou: uma voz antiga que saiu da conta não trava o resto da edição.
        ...(voice !== (hero.voice || '') ? { voice } : {}),
        ...(forget ? { forget_progress: true } : {}),
      })
      toast('Herói atualizado.', 'success')
      await onSaved?.()
    } catch (error) {
      toast(error.message)
      setSaving(false)
    }
  }

  return (
    <Modal title="Editar herói" onClose={onClose}>
      <form onSubmit={save} className="flex flex-col gap-3 text-sm text-secondary">
        <label className="flex flex-col gap-1">Nome
          <input className={field} value={name} maxLength={80} required onChange={(event) => setName(event.target.value)} />
        </label>
        <label className="flex flex-col gap-1">Classe ou papel
          <input className={field} value={classRole} maxLength={80} onChange={(event) => setClassRole(event.target.value)} />
        </label>
        <label className="flex flex-col gap-1">História
          <textarea className={field} rows={4} value={background} maxLength={4000} onChange={(event) => setBackground(event.target.value)} />
        </label>
        <label className="flex flex-col gap-1">Aparência
          <textarea className={field} rows={3} value={appearance} maxLength={4000} onChange={(event) => setAppearance(event.target.value)} />
        </label>
        <div className="flex items-end gap-2">
          <label className="flex min-w-0 flex-1 flex-col gap-1">Voz
            <select className={field} value={voice} onChange={(event) => setVoice(event.target.value)}>
              {heroVoiceOptions(voiceOptions, voice).map((item) => (
                <option key={item.id || 'sem-voz'} value={item.id}>{item.name}</option>
              ))}
            </select>
          </label>
          <NpcVoicePreview name={name} description={background} voice={voice} />
        </div>
        <p className="text-xs text-muted">A voz acompanha o herói nas próximas aventuras em que ele entrar.</p>
        {hasProgress && (
          <label className="flex min-h-11 cursor-pointer items-start gap-2">
            <input type="checkbox" className="mt-0.5 accent-accent-600" checked={forget} onChange={(event) => setForget(event.target.checked)} />
            <span>Esquecer o que ele {heroFacts({ ...hero, class: '' })}</span>
          </label>
        )}
        <p className="text-xs text-muted">Mudar aqui não altera as aventuras em que este herói já está.</p>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className={`min-h-11 rounded-lg border border-subtle px-4 text-sm text-secondary hover:bg-surface ${focusRing}`}>
            Cancelar
          </button>
          <button
            type="submit"
            disabled={saving || !name.trim()}
            className={`min-h-11 rounded-lg bg-accent-pri px-4 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50 ${focusRing}`}
          >
            {saving ? 'Salvando…' : 'Salvar'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
