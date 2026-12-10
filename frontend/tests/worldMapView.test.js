import test from 'node:test'
import assert from 'node:assert/strict'
import {
  boundsOf, convexHull, fitView, neighborInDirection, reachableFrom, regionBorders,
  roadsOf, spacingOf, terrainCells, zoomView,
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
