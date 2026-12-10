import assert from 'node:assert/strict'
import test from 'node:test'
import {
  adventuresByRecent, campaignCover, canManage, coverSrc, fallbackArt, initialOf, worldsForHome,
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
