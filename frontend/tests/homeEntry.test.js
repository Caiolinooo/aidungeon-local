import assert from 'node:assert/strict'
import test from 'node:test'
import {
  ADVENTURE_SORTS, activityTiles, adventuresByRecent, arrangeAdventures, campaignCover, canManage, coverSrc, daysUntilPurge,
  fallbackArt, filterTrash, foldText, hoursLabel, initialOf, purgeLabel, starterStrip, worldsForHome,
} from '../src/pages/homeEntry.js'

test('capa aceita só http(s) ou caminho local, nunca protocolo-relativo', () => {
  assert.equal(coverSrc('https://x/y.png'), 'https://x/y.png')
  assert.equal(coverSrc('/api/images/abc'), '/api/images/abc')
  assert.equal(coverSrc('//evil/x.png'), '')
  assert.equal(coverSrc('javascript:alert(1)'), '')
  assert.equal(coverSrc(null), '')
})

test('gerência segue o backend: dono ou admin', () => {
  assert.equal(canManage(null, 'ana'), false)
  assert.equal(canManage({ user: 'ana' }, 'ana'), true)
  assert.equal(canManage({ user: 'bia' }, 'ana'), false)
  assert.equal(canManage({ user: 'bia' }, ''), false)
  assert.equal(canManage({ user: 'bia', admin: true }, ''), true)
})

test('mundos: cenários locais com capa da própria publicação, publicações sem origem local depois', () => {
  const scenarios = [
    {
      id: 's1', title: 'Vale', owner: 'ana', has_world: true, tags: ['fantasia'],
      story_starts: [{ id: 'a', title: 'A', text: 'x' }, { id: 'b', title: 'B', text: 'y' }],
      world_summary: { premade: [{ name: 'Lia' }], mode_options: [{ id: 'm', name: 'M' }] },
    },
    { id: 's2', title: 'Branco', owner: '', opening_text: '' },
  ]
  const publications = [
    { id: 'p-old', kind: 'scenario', source_id: 's1', cover_image: '/api/images/old', updated_at: '2026-01-01' },
    { id: 'p-new', kind: 'scenario', source_id: 's1', cover_image: '/api/images/new', updated_at: '2026-02-01' },
    { id: 'p-remote', kind: 'scenario', source_id: 'gone', title: 'Ilha', cover_image: 'data:x', like_count: 3 },
    { id: 'p-adv', kind: 'adventure', source_id: 'adv1', title: 'Save' },
  ]
  const worlds = worldsForHome({ scenarios, publications, session: { user: 'ana' } })
  assert.deepEqual(worlds.map((w) => w.key), ['scenario:s1', 'scenario:s2', 'publication:p-remote'])
  const [vale, branco, ilha] = worlds
  assert.equal(vale.cover, '/api/images/new')
  assert.equal(vale.starts, 2)
  assert.equal(vale.premade, 1)
  assert.equal(vale.modes, 1)
  assert.equal(vale.canManage, true)
  assert.equal(branco.starts, 0)
  assert.equal(branco.canManage, false)
  assert.equal(ilha.cover, '')
  assert.equal(ilha.likes, 3)
  assert.equal(ilha.canManage, false)
})

test('sem mundos a lista fica vazia', () => {
  assert.deepEqual(worldsForHome({}), [])
})

test('aventuras ordenadas pela mais recente, sem mutar a original', () => {
  const list = [{ id: 'a', updated_at: '2026-01-01' }, { id: 'b', updated_at: '2026-03-01' }]
  assert.deepEqual(adventuresByRecent(list).map((a) => a.id), ['b', 'a'])
  assert.equal(list[0].id, 'a')
})

test('arte de fallback é estável e inicial respeita acentos', () => {
  assert.equal(fallbackArt('Vale'), fallbackArt('Vale'))
  assert.notEqual(fallbackArt('Vale'), fallbackArt('Ilha'))
  assert.equal(initialOf('  élfico'), 'É')
  assert.equal(initialOf(''), '✦')
})

test('retomada usa a publicação exata ou a origem do cenário', () => {
  const pubs = [
    { id: 'p1', source_id: 'w1', kind: 'scenario', cover_image: '/mundos/a.webp' },
    { id: 'p2', source_id: 'w2', kind: 'scenario', cover_image: '/mundos/b.webp' },
  ]
  assert.equal(campaignCover({ publication_id: 'p2', scenario_id: 'w1' }, pubs), '/mundos/b.webp')
  assert.equal(campaignCover({ scenario_id: 'w1' }, pubs), '/mundos/a.webp')
  assert.equal(campaignCover({ title: 'w1' }, pubs), '')
})

const saves = [
  { id: 'a', title: 'Zênite', description: 'Deserto', action_count: 4, updated_at: '2026-01-03T00:00:00Z', tags: ['areia'] },
  { id: 'b', title: 'ábaco de prata', description: '', action_count: 40, updated_at: '2026-01-01T00:00:00Z', last_excerpt: 'O farol apagou.' },
  { id: 'c', title: 'Farol 10', description: 'Costa', action_count: 40, updated_at: '2026-01-02T00:00:00Z' },
  { id: 'd', title: 'Farol 9', action_count: 0, updated_at: '2026-01-04T00:00:00Z' },
]

test('saves: ordem por recentes, mais ações e nome', () => {
  assert.deepEqual(ADVENTURE_SORTS.map((s) => s.id), ['recent', 'actions', 'name'])
  assert.deepEqual(arrangeAdventures(saves).map((a) => a.id), ['d', 'a', 'c', 'b'])
  // Empate em ações cai na mais recente.
  assert.deepEqual(arrangeAdventures(saves, { sort: 'actions' }).map((a) => a.id), ['c', 'b', 'a', 'd'])
  // Nome ignora acento e maiúscula e ordena número como número (9 antes de 10).
  assert.deepEqual(arrangeAdventures(saves, { sort: 'name' }).map((a) => a.id), ['b', 'd', 'c', 'a'])
  assert.deepEqual(arrangeAdventures(null), [])
  // Não mexe na lista original.
  assert.deepEqual(saves.map((a) => a.id), ['a', 'b', 'c', 'd'])
})

test('saves: filtro por texto olha título, descrição, último trecho e tags, sem acento', () => {
  assert.equal(foldText('Faróis ÁGUA'), 'farois agua')
  assert.deepEqual(arrangeAdventures(saves, { query: 'FAROL' }).map((a) => a.id), ['d', 'c', 'b'])
  assert.deepEqual(arrangeAdventures(saves, { query: 'zenite' }).map((a) => a.id), ['a'])
  assert.deepEqual(arrangeAdventures(saves, { query: 'areia' }).map((a) => a.id), ['a'])
  assert.deepEqual(arrangeAdventures(saves, { query: '  ' }).length, 4)
  assert.deepEqual(arrangeAdventures(saves, { query: 'nada disso' }), [])
  assert.deepEqual(arrangeAdventures(saves, { query: 'farol', sort: 'name' }).map((a) => a.id), ['b', 'd', 'c'])
})

test('lixeira: dias até apagar de vez', () => {
  const now = Date.parse('2026-02-01T12:00:00Z')
  assert.equal(daysUntilPurge('2026-02-11T12:00:00Z', now), 10)
  assert.equal(daysUntilPurge('2026-02-01T18:00:00Z', now), 1)
  assert.equal(daysUntilPurge('2026-01-20T00:00:00Z', now), 0)
  assert.equal(daysUntilPurge('', now), null)
  assert.equal(purgeLabel('2026-02-11T12:00:00Z', now), 'some em 10 dias')
  assert.equal(purgeLabel('2026-02-02T11:00:00Z', now), 'some amanhã')
  assert.equal(purgeLabel('2026-01-20T00:00:00Z', now), 'some hoje')
  assert.equal(purgeLabel(null, now), '')
})

test('faixa "Comece por aqui": mundos originais na ordem do backend, cenário antes da publicação', () => {
  const worlds = [
    { key: 'scenario:s2', title: 'Hélio' }, { key: 'publication:p1', title: 'Varra (pub)' },
    { key: 'scenario:s1', title: 'Varra' }, { key: 'scenario:s9', title: 'Do jogador' },
  ]
  const starters = [
    { title: 'Varra', scenario_id: 's1', publication_id: 'p1' },
    { title: 'Hélio', scenario_id: 's2', publication_id: null },
    { title: 'Sertão', scenario_id: null, publication_id: 'p7' },
    { title: 'Só publicado', scenario_id: 'apagado', publication_id: 'p1' },
  ]
  assert.deepEqual(starterStrip(worlds, starters).map((w) => w.title), ['Varra', 'Hélio', 'Varra (pub)'])
  assert.deepEqual(starterStrip(worlds, []), [])
  assert.deepEqual(starterStrip(null, null), [])
})

test('horas estimadas viram texto curto', () => {
  assert.equal(hoursLabel(0), '0 min')
  assert.equal(hoursLabel(0.5), '30 min')
  assert.equal(hoursLabel(0.01), '1 min')
  assert.equal(hoursLabel(3.5), '3,5 h')
  assert.equal(hoursLabel(12), '12 h')
  assert.equal(hoursLabel(undefined), '0 min')
})

test('lixeira: busca por título mantém a ordem do backend', () => {
  const trash = [{ id: 'x', title: 'Maré Alta' }, { id: 'y', title: 'Cinzas' }, { id: 'z', title: 'A maré baixa' }]
  assert.deepEqual(filterTrash(trash, 'mare').map((t) => t.id), ['x', 'z'])
  assert.deepEqual(filterTrash(trash, '').map((t) => t.id), ['x', 'y', 'z'])
  assert.deepEqual(filterTrash(null, 'a'), [])
})

test('cartão Minha atividade: quatro números, vazio para conta nova', () => {
  assert.deepEqual(activityTiles(null), [])
  assert.deepEqual(activityTiles({ turns: 0, adventures: 0, worlds_created: 0, hours: 0 }), [])
  const tiles = activityTiles({ turns: 1234, adventures: 1, shared_tables: 2, worlds_created: 3, hours: 12.5 })
  assert.deepEqual(tiles.map((t) => [t.value, t.label]), [
    ['1.234', 'turnos jogados'], ['1', 'aventura'], ['3', 'mundos criados'], ['12,5 h', 'de jogo (estimado)'],
  ])
  assert.equal(tiles[1].hint, '+ 2 mesas de outros anfitriões')
  assert.equal(activityTiles({ turns: 1, adventures: 2, worlds_created: 1, hours: 0.2 })[0].label, 'turno jogado')
})
