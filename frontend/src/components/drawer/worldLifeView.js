// Mundo vivo na aba NPCs e no Diário: relações entre NPCs em palavras,
// últimos acontecimentos do NPC (life.npcs[].events) e a chave das notícias
// novas (life.news) para marcar como vistas.

// Ficha: sheet.relations[card_id] = {trust, fear, affinity} de 0 a 100. Sem o
// campo, os padrões de backend/app/progression.relation_with.
const RELATION_DEFAULTS = { trust: 40, fear: 10, affinity: 30 }

// Cortes, na ordem de precedência (a primeira que bate vence):
//   teme    fear ≥ 60 (o medo manda no que o NPC faz)
//   odeia   affinity ≤ 10
//   ama     affinity ≥ 75 (romance do npc_sim começa em 70)
//   rival   affinity ≤ 25 e trust ≤ 35 (uma briga tira 10 de cada)
//   confia  trust ≥ 65
// Relação morna não vira palavra.
const RELATION_RULES = [
  ['teme', (r) => r.fear >= 60, (r) => r.fear],
  ['odeia', (r) => r.affinity <= 10, (r) => 100 - r.affinity],
  ['ama', (r) => r.affinity >= 75, (r) => r.affinity],
  ['rival', (r) => r.affinity <= 25 && r.trust <= 35, (r) => 200 - r.affinity - r.trust],
  ['confia', (r) => r.trust >= 65, (r) => r.trust],
]

// Ordem na tela: o mais forte primeiro.
const RELATION_ORDER = ['odeia', 'ama', 'teme', 'rival', 'confia']

// Como a palavra entra na frase: "confia em Rui", "rival de Tomás".
export const RELATION_LEAD = {
  ama: 'ama',
  confia: 'confia em',
  teme: 'teme',
  odeia: 'odeia',
  rival: 'rival de',
}

const MAX_RELATIONS = 3
const MAX_EVENTS = 3

function clean(value, limit = 160) {
  return String(value ?? '').replace(/\s+/g, ' ').trim().slice(0, limit)
}

function level(raw, key) {
  const number = Number.parseInt(raw?.[key], 10)
  return Number.isFinite(number) ? Math.max(0, Math.min(100, number)) : RELATION_DEFAULTS[key]
}

function read(raw) {
  return { trust: level(raw, 'trust'), fear: level(raw, 'fear'), affinity: level(raw, 'affinity') }
}

function match(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const rel = read(raw)
  for (const [word, hit, strength] of RELATION_RULES) {
    if (hit(rel)) return { word, strength: strength(rel) }
  }
  return null
}

// {trust, fear, affinity} -> 'ama' | 'confia' | 'teme' | 'odeia' | 'rival' | ''
export function relationWord(relation) {
  return match(relation)?.word || ''
}

function reasonOf(relation) {
  const direct = clean(relation.reason || relation.last_reason, 120)
  if (direct) return direct
  const history = Array.isArray(relation.history) ? relation.history : []
  for (let i = history.length - 1; i >= 0; i -= 1) {
    const item = history[i]
    const text = clean(typeof item === 'string' ? item : item?.reason || item?.text, 120)
    if (text) return text
  }
  return ''
}

// sheet.relations -> até 3 [{id, name, word, text, reason}], só com NPCs que
// existem (nameById) e só as relações que viram palavra.
export function relationWords(sheet, nameById = {}, limit = MAX_RELATIONS) {
  const raw = sheet?.relations && typeof sheet.relations === 'object' ? sheet.relations : {}
  const rows = []
  for (const [id, relation] of Object.entries(raw)) {
    const name = clean(nameById?.[id], 80)
    const found = name ? match(relation) : null
    if (!found) continue
    rows.push({
      id,
      name,
      word: found.word,
      text: `${RELATION_LEAD[found.word]} ${name}`,
      reason: reasonOf(relation),
      rank: RELATION_ORDER.indexOf(found.word),
      strength: found.strength,
    })
  }
  return rows
    .sort((a, b) => a.rank - b.rank || b.strength - a.strength || a.name.localeCompare(b.name, 'pt-BR'))
    .slice(0, limit)
    .map(({ id, name, word, text, reason }) => ({ id, name, word, text, reason }))
}

// life.npcs[].events (textos, do mais novo ao mais velho) -> até 3.
export function npcEvents(lifeNpc, limit = MAX_EVENTS) {
  const list = Array.isArray(lifeNpc?.events) ? lifeNpc.events : []
  return list
    .map((item) => clean(typeof item === 'string' ? item : item?.text, 240))
    .filter(Boolean)
    .slice(0, limit)
}

// newsItems(life.news) -> 'e1|e3' com os ids novos; '' quando não há novidade.
export function unseenNewsKey(items) {
  if (!Array.isArray(items)) return ''
  return items.filter((item) => item?.new === true && item.id != null).map((item) => String(item.id)).join('|')
}
