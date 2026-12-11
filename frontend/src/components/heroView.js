// Heróis salvos ("passaporte"): textos curtos usados na Home, na ficha e ao começar um mundo.

/** "Guerreira · guarda nível 3 e 2 itens" — classe e o que o herói leva se o anfitrião permitir. */
export function heroFacts(hero) {
  const items = Array.isArray(hero?.items) ? hero.items.length : 0
  const kept = [
    Number(hero?.level) > 1 ? `nível ${hero.level}` : '',
    items ? `${items} ${items === 1 ? 'item' : 'itens'}` : '',
  ].filter(Boolean).join(' e ')
  return [String(hero?.class || '').trim(), kept ? `guarda ${kept}` : ''].filter(Boolean).join(' · ')
}

export function heroHasProgress(hero) {
  return Number(hero?.level) > 1 || (Array.isArray(hero?.items) && hero.items.length > 0)
}

/** Herói já salvo a partir deste personagem (mesmo nome), para atualizar em vez de duplicar. */
export function heroForCharacter(heroes = [], name = '') {
  const wanted = String(name || '').trim().toLowerCase()
  if (!wanted) return null
  return (heroes || []).find((hero) => String(hero?.name || '').trim().toLowerCase() === wanted) || null
}
