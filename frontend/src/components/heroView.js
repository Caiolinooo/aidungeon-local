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

// --------------------------------------------- entrar numa mesa com um herói
export const NEW_CHARACTER = { id: '', name: 'Novo personagem', hint: 'Você cria a ficha ao entrar na mesa.' }

/** Opções de "com quem você entra": personagem novo primeiro, depois os heróis salvos. */
export function joinChoices(heroes = []) {
  return [
    NEW_CHARACTER,
    ...(heroes || []).filter((hero) => hero?.id).map((hero) => ({
      id: hero.id, name: hero.name || 'Herói', hint: heroFacts(hero) || 'Herói salvo', hero,
    })),
  ]
}

/** A escolha só aparece quando muda algo: há heróis salvos, a mesa aceita
 * personagem próprio, tem lugar e o jogador ainda não tem personagem nela. */
export function needsHeroChoice(preview, heroes = []) {
  return Boolean(preview && preview.heroes_allowed && preview.needs_character
    && !preview.full && (heroes || []).length > 0)
}

/** "Mesa de Ana · 2 de 5 lugares", para quem ainda vai entrar. */
export function inviteLine(preview = {}) {
  const who = preview?.owner ? `Mesa de ${preview.owner}` : 'Mesa'
  const max = Number(preview?.max_seats) || 0
  return max ? `${who} · ${Number(preview.players) || 0} de ${max} lugares` : who
}

/** O que o herói escolhido leva. `carry`: regra do anfitrião (null = ainda não se sabe). */
export function carryHint(hero, carry = null) {
  if (!hero || !heroHasProgress(hero)) return ''
  if (carry === true) return 'O anfitrião desta mesa deixa trazer nível e itens.'
  if (carry === false) return 'Nesta mesa o herói começa no nível 1, sem os itens guardados.'
  return 'Nível e itens só entram se o anfitrião da mesa permitir.'
}

/** Aviso depois de entrar com `hero_id`; vazio quando não há o que dizer. */
export function joinNotice(result) {
  const hero = result?.hero
  if (!hero) return ''
  if (!hero.applied) return hero.message || 'O herói não foi usado nesta mesa.'
  return `Você entrou como ${hero.name || 'seu herói'}.${hero.carried ? ' Nível e itens vieram junto.' : ''}`
}

// ------------------------------------------------------------- voz do herói
/** Opções do seletor de voz: "sem voz", as vozes da conta e a atual, mesmo que
 * não esteja mais na lista (voz clonada apagada, servidor de voz fora do ar). */
export function heroVoiceOptions(options = [], current = '') {
  const known = (options || []).filter((item) => item?.id)
  const rows = [{ id: '', name: 'Sem voz' }, ...known.map((item) => ({ id: item.id, name: item.name || item.id }))]
  if (current && !known.some((item) => item.id === current)) rows.push({ id: current, name: current })
  return rows
}

/** Nome da voz para o cartão do herói ("" = sem voz). */
export function heroVoiceName(hero, options = []) {
  const voice = String(hero?.voice || '')
  if (!voice) return ''
  return (options || []).find((item) => item?.id === voice)?.name || voice
}
