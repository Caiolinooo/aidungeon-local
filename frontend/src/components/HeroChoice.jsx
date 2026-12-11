import { useEffect, useState } from 'react'

import { listHeroes } from '../api/heroes.js'
import { carryHint, joinChoices } from './heroView.js'
import { HeroPortrait } from './SavedHeroes.jsx'

// "Com quem você entra?": personagem novo ou um dos heróis salvos da conta.
// Passe `heroes` já lidos, ou deixe sem para ele buscar. Sem heróis salvos não
// mostra nada (só existe a opção de criar o personagem na mesa).
// `value` é o id do herói escolhido ('' = personagem novo). `carry`: se o
// anfitrião deixa trazer nível e itens (null = a tela não sabe).
export default function HeroChoice({ heroes: given, value = '', onChange, carry = null, disabled = false }) {
  const [fetched, setFetched] = useState(null)

  useEffect(() => {
    if (given) return undefined
    let alive = true
    listHeroes().then((list) => { if (alive) setFetched(list) }).catch(() => {})
    return () => { alive = false }
  }, [given])

  const heroes = given || fetched || []
  if (heroes.length === 0) return null
  const choices = joinChoices(heroes)
  const chosen = choices.find((choice) => choice.id === value) || choices[0]
  const hint = carryHint(chosen.hero, carry)

  return (
    <fieldset className="flex min-w-0 flex-col gap-2" disabled={disabled}>
      <legend className="mb-1 text-sm font-semibold text-primary">Com quem você entra?</legend>
      <div className="flex max-h-72 flex-col gap-2 overflow-y-auto pr-1">
        {choices.map((choice) => {
          const on = choice.id === chosen.id
          return (
            <label
              key={choice.id || 'novo'}
              className={`flex min-h-14 cursor-pointer items-center gap-3 rounded-xl border p-2 text-left transition focus-within:ring-2 focus-within:ring-inset focus-within:ring-accent-pri ${on
                ? 'border-accent-pri/60 bg-accent-pri/10'
                : 'border-subtle bg-surface hover:bg-elevated'}`}
            >
              <input
                type="radio"
                name="hero-choice"
                className="sr-only"
                checked={on}
                onChange={() => onChange?.(choice.id)}
              />
              {choice.hero ? (
                <HeroPortrait hero={choice.hero} className="h-12 w-12" />
              ) : (
                <span aria-hidden="true" className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-dashed border-subtle text-xl text-muted">+</span>
              )}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold text-primary">{choice.name}</span>
                <span className="block truncate text-xs text-muted">{choice.hint}</span>
              </span>
              <span aria-hidden="true" className={`h-3 w-3 shrink-0 rounded-full border ${on ? 'border-accent-pri bg-accent-pri' : 'border-subtle'}`} />
            </label>
          )
        })}
      </div>
      <p className="min-h-4 text-xs text-muted" aria-live="polite">
        {chosen.hero ? `Ficha, história, retrato e voz vêm com o herói. ${hint}`.trim() : ''}
      </p>
    </fieldset>
  )
}
