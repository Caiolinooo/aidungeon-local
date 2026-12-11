import test from 'node:test'
import assert from 'node:assert/strict'
import {
  boundsOf, convexHull, fitView, neighborInDirection, reachableFrom, regionBorders,
  roadsOf, spacingOf, terrainCells, zoomView, artFileProblem, ART_MAX_BYTES,
} from '../src/components/worldMapView.js'

const loc = (id, x, y, extra = {}) => ({ id, title: id, position: { x, y }, links: [], ...extra })

test('reachable only through known links from the current place', () => {
  const current = loc('a', 0, 0, {
    current: true,
    links: [
      { id: 'l1', to_card_id: 'b', hidden: false, distance_km: 4 },
      { id: 'l2', from_card_id: 'a', hidden: true },
    ],
  })
  const out = reachableFrom(current)
  assert.deepEqual(Object.keys(out), ['b'])
  assert.equal(out.b.distance_km, 4)
  assert.deepEqual(reachableFrom(null), {})
})

test('roads skip fog exits and duplicates', () => {
  const a = loc('a', 0, 0, { links: [{ id: 'l1', to_card_id: 'b', hidden: false }, { id: 'h', hidden: true }] })
  const b = loc('b', 10, 0, { links: [{ id: 'l1', to_card_id: 'a', hidden: false }] })
  const roads = roadsOf([a, b])
  assert.equal(roads.length, 1)
  assert.deepEqual([roads[0].fromId, roads[0].toId].sort(), ['a', 'b'])
})

test('view fits every visible place and keeps the screen aspect', () => {
  const places = [loc('a', 0, 0), loc('b', 30, 10), loc('c', -5, 20)]
  const b = boundsOf(places)
  for (const p of places) {
    assert.ok(p.position.x > b.x && p.position.x < b.x + b.w)
    assert.ok(p.position.y > b.y && p.position.y < b.y + b.h)
  }
  const v = fitView(b, 2)
  assert.ok(Math.abs(v.w / v.h - 2) < 1e-9)
  assert.ok(v.w >= b.w && v.h >= b.h)
  const z = zoomView(v, 0.5, { x: 0, y: 0 })
  assert.ok(Math.abs(z.w - v.w / 2) < 1e-9)
})

test('region border uses only visible places and wraps them', () => {
  const places = [
    loc('a', 0, 0, { hierarchy: { region: 'Serra' } }),
    loc('b', 10, 0, { hierarchy: { region: 'Serra' } }),
    loc('c', 50, 50, { hierarchy: { region: '' } }),
  ]
  const borders = regionBorders(places)
  assert.equal(borders.length, 1)
  assert.equal(borders[0].label, 'Serra')
  const xs = borders[0].hull.map((p) => p.x)
  assert.ok(Math.min(...xs) < 0 && Math.max(...xs) > 10)
  assert.equal(convexHull([{ x: 0, y: 0 }, { x: 1, y: 1 }, { x: 2, y: 0 }, { x: 1, y: 0.2 }]).length, 3)
})

test('terrain is a pure function of seed and place, not of the camera', () => {
  const s = spacingOf([loc('a', 0, 0), loc('b', 10, 0)])
  assert.equal(s, 10)
  const one = terrainCells(42, { x: 0, y: 0, w: 40, h: 40 }, s)
  const two = terrainCells(42, { x: -20, y: -20, w: 80, h: 80 }, s)
  const byKey = new Map(two.map((c) => [c.key, c]))
  for (const cell of one) assert.deepEqual(byKey.get(cell.key), cell)
  const other = terrainCells(43, { x: 0, y: 0, w: 40, h: 40 }, s)
  assert.notDeepEqual(one.map((c) => c.kind), other.map((c) => c.kind))
  assert.ok(terrainCells(1, { x: 0, y: 0, w: 100000, h: 100000 }, s).length <= 1600)
})

test('arrow keys move to the nearest place in that direction', () => {
  const places = [loc('mid', 0, 0), loc('east', 10, 1), loc('north', 0, -10), loc('farEast', 40, 0)]
  assert.equal(neighborInDirection(places, 'mid', 'ArrowRight'), 'east')
  assert.equal(neighborInDirection(places, 'mid', 'ArrowUp'), 'north')
  assert.equal(neighborInDirection(places, 'mid', 'ArrowLeft'), null)
})

// --- nível da região, pontos de viagem, reinos e viagem como turno ---------

test('level label reads the region range', async () => {
  const { levelLabel } = await import('../src/components/worldMapView.js')
  assert.equal(levelLabel({ level_range: [1, 3] }), 'Nv 1–3')
  assert.equal(levelLabel({ level_range: [5, 5] }), 'Nv 5')
  assert.equal(levelLabel({ level_range: [7, 2] }), 'Nv 2–7')
  assert.equal(levelLabel({ level_range: null }), '')
  assert.equal(levelLabel({ level_range: ['a', 2] }), '')
  assert.equal(levelLabel({}), '')
})

test('travel points list only other discovered points without a direct road', async () => {
  const { travelPointsFrom } = await import('../src/components/worldMapView.js')
  const here = loc('a', 0, 0, { current: true, travel_point: true, links: [{ id: 'l', to_card_id: 'b', hidden: false }] })
  const places = [
    here,
    loc('b', 1, 0, { travel_point: true }), // já tem rota: botão normal
    loc('c', 2, 0, { travel_point: true }),
    loc('d', 3, 0, { travel_point: true, locked: true }),
    loc('e', 4, 0),
  ]
  const ids = (rows) => rows.map((row) => row.id)
  assert.deepEqual(ids(travelPointsFrom(here, places, reachableFrom(here))), ['c'])
  // Fora de um ponto de viagem não há salto.
  assert.deepEqual(travelPointsFrom({ ...here, travel_point: false }, places, {}), [])
  assert.deepEqual(travelPointsFrom(null, places, {}), [])
})

test('realm panel puts open realms first and hides what a locked realm is', async () => {
  const { realmRows, realmSummary } = await import('../src/components/worldMapView.js')
  const realms = [
    { name: 'Abismo', description: 'Onde o mar acaba.', known: false },
    { name: 'Costa', description: 'Vilas de pesca.', known: true },
    { name: '  ' },
  ]
  assert.deepEqual(realmRows(realms), [
    { name: 'Costa', known: true, description: 'Vilas de pesca.' },
    { name: 'Abismo', known: false, description: '' },
  ])
  assert.equal(realmSummary(realms), '1 de 2 reinos abertos')
  assert.equal(realmSummary([]), '')
  assert.deepEqual(realmRows(undefined), [])
})

test('travel request and the guards that hold a trip', async () => {
  const { travelBlocker, travelRequest } = await import('../src/components/worldMapView.js')
  assert.deepEqual(travelRequest({ cardId: 'abc' }), { card_id: 'abc' })
  assert.deepEqual(travelRequest({ linkId: 'l1', cardId: 'abc' }), { link_id: 'l1' })
  assert.equal(travelRequest({}), null)
  assert.equal(travelBlocker({}), '')
  assert.match(travelBlocker({ coopActive: true }), /rodada/i)
  assert.match(travelBlocker({ turnBlocked: true }), /vez/)
  assert.match(travelBlocker({ generating: true }), /narração/)
  assert.match(travelBlocker({ adventureOver: true, coopActive: true }), /terminou/)
  assert.match(travelBlocker({ needsCharacter: true }), /personagem/)
})

test('a ilustração enviada pelo dono precisa ser PNG, JPEG ou WebP de até 8 MB', () => {
  assert.equal(artFileProblem(null), 'Escolha um arquivo de imagem.')
  assert.equal(artFileProblem({ name: 'porto.png', type: 'image/png', size: 2048 }), '')
  assert.equal(artFileProblem({ name: 'porto.JPG', type: 'image/jpeg', size: 2048 }), '')
  // Navegador que não informa o tipo: vale a extensão.
  assert.equal(artFileProblem({ name: 'porto.webp', type: '', size: 2048 }), '')
  assert.equal(artFileProblem({ name: 'porto.gif', type: 'image/gif', size: 2048 }), 'Envie uma imagem PNG, JPEG ou WebP.')
  assert.equal(artFileProblem({ name: 'porto.txt', type: '', size: 2048 }), 'Envie uma imagem PNG, JPEG ou WebP.')
  assert.equal(artFileProblem({ name: 'porto.png', type: 'image/png', size: 0 }), 'O arquivo está vazio.')
  assert.equal(artFileProblem({ name: 'porto.png', type: 'image/png', size: ART_MAX_BYTES + 1 }), 'A imagem passa de 8 MB.')
})
