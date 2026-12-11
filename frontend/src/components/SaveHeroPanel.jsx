import { useEffect, useState } from 'react'
import { BookmarkPlus } from 'lucide-react'

import { listHeroes, saveHero } from '../api/heroes.js'
import { heroForCharacter } from './heroView.js'
import { useToast } from './Toast.jsx'

// "Salvar meu herói" na ficha: guarda nome, história, retrato e voz na conta
// para usar em outros mundos. Nível e itens são opcionais e só valem onde o
// anfitrião permitir.
export default function SaveHeroPanel({ adventureId, characterName, disabled = false }) {
  const toast = useToast()
  const [heroes, setHeroes] = useState([])
  const [withProgress, setWithProgress] = useState(false)
  const [saving, setSaving] = useState(false)
  const existing = heroForCharacter(heroes, characterName)

  useEffect(() => {
    let alive = true
    listHeroes().then((list) => { if (alive) setHeroes(list) }).catch(() => {})
    return () => { alive = false }
  }, [])

  const save = async () => {
    setSaving(true)
    try {
      const hero = await saveHero({ adventureId, withProgress, heroId: existing?.id })
      setHeroes((list) => [hero, ...list.filter((item) => item.id !== hero.id)])
      toast(`${hero.name} está em “Meus heróis”, na tela inicial.`, 'success')
    } catch (error) {
      toast(error.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <section aria-label="Herói salvo" className="flex flex-col gap-2 rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
      <div>
        <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">Levar para outros mundos</p>
        <p className="text-xs text-zinc-400">
          Guarda nome, história, retrato e voz da ficha já salva. Mudou algo agora? Salve a ficha antes.
        </p>
      </div>
      <label className="flex min-h-11 cursor-pointer items-start gap-2 text-sm text-zinc-300">
        <input
          type="checkbox"
          className="mt-0.5 accent-emerald-600"
          checked={withProgress}
          disabled={disabled || saving}
          onChange={(event) => setWithProgress(event.target.checked)}
        />
        <span>
          Guardar também nível e itens
          <span className="block text-xs text-zinc-500">Só entram em aventuras em que o anfitrião permitir; senão o herói começa no nível 1.</span>
        </span>
      </label>
      <button
        type="button"
        onClick={save}
        disabled={disabled || saving}
        className="inline-flex min-h-11 items-center justify-center gap-2 self-start rounded-lg border border-emerald-700 px-4 text-sm font-semibold text-emerald-300 hover:bg-emerald-950/50 disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-500"
      >
        <BookmarkPlus className="h-4 w-4" aria-hidden="true" />
        {saving ? 'Salvando…' : existing ? 'Atualizar herói salvo' : 'Salvar meu herói'}
      </button>
    </section>
  )
}
