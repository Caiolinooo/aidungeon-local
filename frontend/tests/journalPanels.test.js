import assert from 'node:assert/strict'
import test from 'node:test'
import { filterByQuery, foldText, matchesQuery } from '../src/components/drawer/listSearch.js'
import { questGroups, requiresText, rewardText } from '../src/components/drawer/questView.js'
import { filterInventory, inventoryFilters } from '../src/components/drawer/inventoryView.js'
import { achievementBadges } from '../src/components/drawer/simTabView.js'

// --- busca compartilhada dos painéis ---

test('busca ignora acento, caixa e espaço sobrando', () => {
  assert.equal(foldText('  Poção   de CURA '), 'pocao de cura')
  assert.equal(matchesQuery('pocao', 'Poção de cura'), true)
  assert.equal(matchesQuery('CURA poção', 'Poção de cura'), true)
  assert.equal(matchesQuery('veneno', 'Poção de cura'), false)
})

test('busca vazia deixa tudo passar e cada palavra pode estar num campo', () => {
  assert.equal(matchesQuery('', 'qualquer'), true)
  assert.equal(matchesQuery('   ', null), true)
  assert.equal(matchesQuery('raio fogo', 'Raio', ['dano de fogo']), true)
  // Uma palavra não se forma juntando o fim de um campo com o começo do outro.
  assert.equal(matchesQuery('raiodano', 'Raio', 'dano'), false)
})

test('filterByQuery filtra pelos campos escolhidos e aguenta lista ruim', () => {
  const rows = [{ name: 'Golpe Poderoso', description: 'bate forte' }, { name: 'Esquiva', description: 'sai do caminho' }]
  assert.deepEqual(filterByQuery(rows, 'forte', (row) => [row.name, row.description]).map((row) => row.name), ['Golpe Poderoso'])
  assert.equal(filterByQuery(rows, '', (row) => row.name), rows)
  assert.deepEqual(filterByQuery(null, 'x', (row) => row.name), [])
})

// --- diário de missões ---

const QUESTS = [
  { id: 'a', title: 'Achar o sino', status: 'accepted', stages: [{ title: 'Subir a torre' }] },
  { id: 'b', title: 'Entregar a carta', status: 'available' },
  { id: 'c', title: 'Segredo do rei', status: 'hidden' },
  { id: 'd', title: 'Planejada', status: 'planned' },
  { id: 'e', title: 'Velha dívida', status: 'completed' },
  { id: 'f', title: 'Salvar a vila', status: 'failed' },
  { id: 'g', title: 'Ver o mar', status: 'completed', personal: true, mine: true },
  { id: 'h', title: 'Aprender a forjar', status: 'accepted', personal: true, mine: true },
  { id: 'i', title: 'Vingança', status: 'accepted', personal: true, mine: false, owner_user: 'Mira' },
]

test('missões se dividem em ativas, disponíveis, bastidores e fechadas', () => {
  const groups = questGroups(QUESTS)
  assert.deepEqual(groups.active.map((q) => q.id), ['a'])
  assert.deepEqual(groups.available.map((q) => q.id), ['b'])
  assert.deepEqual(groups.backstage.map((q) => q.id), ['c', 'd'])
  assert.deepEqual(groups.closed.map((q) => q.id), ['e', 'f'])
})

test('objetivo pessoal fica à parte: os meus (aberto primeiro) e os dos outros', () => {
  const groups = questGroups(QUESTS)
  assert.deepEqual(groups.goals.map((q) => q.id), ['h', 'g'])
  assert.deepEqual(groups.otherGoals.map((q) => q.id), ['i'])
  assert.equal(groups.active.some((q) => q.personal), false)
})

test('busca do diário olha título, descrição e estágios', () => {
  assert.deepEqual(questGroups(QUESTS, 'torre').active.map((q) => q.id), ['a'])
  assert.deepEqual(questGroups(QUESTS, 'divida').closed.map((q) => q.id), ['e'])
  const none = questGroups(QUESTS, 'dragão')
  assert.equal(Object.values(none).every((rows) => rows.length === 0), true)
  assert.deepEqual(questGroups(null), { active: [], available: [], backstage: [], closed: [], goals: [], otherGoals: [] })
})

test('recompensa mostra XP, ouro e itens; sem nada fica vazia', () => {
  const quest = { xp: 40, reward: { xp: 40, gold: 30, items: [{ name: 'Chave de bronze', qty: 1 }, { name: 'Tocha', qty: 2 }] } }
  assert.equal(rewardText(quest), '40 XP · 30 de ouro · Chave de bronze, Tocha ×2')
  assert.equal(rewardText({ reward: { xp: 0, gold: 12, items: [] } }, 'Coroas'), '12 de coroas')
  assert.equal(rewardText({ xp: 25 }), '25 XP')
  assert.equal(rewardText({ reward: { xp: 0, gold: 0, items: [] } }), '')
  assert.equal(rewardText(null), '')
})

test('exigências dizem o que vem antes e escondem título que o jogador não vê', () => {
  assert.equal(requiresText({ requires: [{ id: 'a', title: 'A chave', done: true }, { id: 'b', title: '', done: false }] }),
    'Depois de: A chave (feita), outra missão')
  assert.equal(requiresText({}), '')
})

// --- inventário ---

const INVENTORY = [{ name: 'Espada', qty: 1, equipped: 'arma' }, { name: 'Cálice', qty: 1 }, { name: 'Erva', qty: 3 }, { name: 'Pedra', qty: 1 }]
const INFO = {
  Espada: { category: 'weapon', tier: 'comum', description: 'lâmina velha' },
  Cálice: { category: 'Relíquia', tier: 'Raro', category_color: '#C9A227' },
  Erva: { category: 'relíquia', tier: 'comum' },
}
const CATEGORIES = [{ name: 'Relíquia', color: '#C9A227' }]

test('chips do inventário contam categorias e níveis que existem, com a cor do autor', () => {
  const filters = inventoryFilters(INVENTORY, INFO, CATEGORIES)
  assert.deepEqual(filters.categories, [
    { id: 'weapon', label: 'Armas', color: '', count: 1 },
    { id: 'reliquia', label: 'Relíquia', color: '#C9A227', count: 2 },
  ])
  assert.deepEqual(filters.tiers, [{ id: 'comum', label: 'comum', count: 2 }, { id: 'raro', label: 'Raro', count: 1 }])
})

test('uma opção só não vira chip', () => {
  const filters = inventoryFilters([{ name: 'Espada', qty: 1 }], INFO, CATEGORIES)
  assert.deepEqual(filters, { categories: [], tiers: [] })
  assert.deepEqual(inventoryFilters(null, null, null), { categories: [], tiers: [] })
})

test('inventário filtra por categoria, nível e busca ao mesmo tempo', () => {
  const names = (opts) => filterInventory(INVENTORY, INFO, opts).map((row) => row.name)
  assert.deepEqual(names({}), ['Espada', 'Cálice', 'Erva', 'Pedra'])
  assert.deepEqual(names({ category: 'reliquia' }), ['Cálice', 'Erva'])
  assert.deepEqual(names({ category: 'reliquia', tier: 'raro' }), ['Cálice'])
  assert.deepEqual(names({ query: 'lamina' }), ['Espada'])
  assert.deepEqual(names({ tier: 'comum', query: 'erva' }), ['Erva'])
  assert.deepEqual(names({ query: 'arma' }), ['Espada'])
})

// --- conquistas ---

test('conquistas viram selos com progresso só nas que contam', () => {
  const badges = achievementBadges({ achievements: [
    { id: 'first_quest', title: 'Primeira missão', description: 'Conclua uma missão.', unlocked: true, progress: { value: 1, target: 1 } },
    { id: 'hundred_turns', title: 'Cem turnos', description: 'Mande 100 ações.', unlocked: false, progress: { value: 42, target: 100 } },
    { id: 'first_world', title: 'Criador de mundos', description: 'Crie um mundo.', unlocked: false, progress: { value: 0, target: 1 } },
    { id: 'x' },
  ] })
  assert.deepEqual(badges.map((row) => [row.id, row.unlocked, row.progress]), [
    ['first_quest', true, ''], ['hundred_turns', false, '42/100'], ['first_world', false, ''],
  ])
  assert.equal(badges[0].hint, 'Conclua uma missão. Conquistada.')
  assert.equal(badges[1].hint, 'Mande 100 ações. 42 de 100.')
  assert.equal(badges[2].hint, 'Crie um mundo. Ainda não.')
  assert.deepEqual(achievementBadges(null), [])
})
