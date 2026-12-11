import assert from 'node:assert/strict'
import test from 'node:test'
import {
  applyMark,
  cleanCollection,
  countText,
  downloadName,
  emptyText,
  groupByAdventure,
  kindLabel,
  playLink,
  portraitProgressView,
  searchParams,
} from '../src/pages/galleryView.js'

const items = [
  { id: 'a1', adventure_id: 'a', adventure_title: 'Costa Cinzenta', kind: 'scene', label: 'Ada no cais' },
  { id: 'b1', adventure_id: 'b', adventure_title: '', kind: 'portrait', label: 'Bram' },
  { id: 'a2', adventure_id: 'a', adventure_title: 'Costa Cinzenta', kind: 'item', label: 'Anel' },
]

test('agrupa por aventura mantendo a ordem da API', () => {
  const groups = groupByAdventure(items)
  assert.deepEqual(groups.map((g) => [g.id, g.title, g.items.map((i) => i.id)]), [
    ['a', 'Costa Cinzenta', ['a1', 'a2']],
    ['b', 'Aventura sem título', ['b1']],
  ])
  assert.deepEqual(groupByAdventure(null), [])
})

test('filtros viram parâmetros da busca', () => {
  assert.deepEqual(searchParams({ q: '  ada ', kind: 'portrait' }), { q: 'ada', kind: 'portrait', adventureId: '' })
  assert.equal(searchParams({ scope: 'favorites' }).favorite, true)
  assert.equal(searchParams({ scope: 'collection', collection: '  Capas   boas ' }).collection, 'Capas boas')
  assert.equal(searchParams({ scope: 'collection', collection: ' ' }).collection, undefined)
  assert.equal(cleanCollection('x'.repeat(80)).length, 60)
})

test('textos de vazio e de contagem', () => {
  assert.match(emptyText({ q: 'dragão' }), /dragão/)
  assert.match(emptyText({ scope: 'favorites' }), /favorita/)
  assert.match(emptyText({ kind: 'item' }), /tipo/)
  assert.match(emptyText({}), /aparecem aqui/)
  assert.equal(countText(1, 1), '1 imagem')
  assert.equal(countText(12, 12), '12 imagens')
  assert.equal(countText(120, 340), '120 de 340 imagens')
  assert.equal(countText(0, 0), '')
  assert.equal(kindLabel('backdrop'), 'Cenário')
  assert.equal(kindLabel('outro'), 'Imagem')
})

test('progresso do lote de retratos', () => {
  assert.deepEqual(portraitProgressView(null), { text: '', fraction: 0, busy: false, canQueue: false })
  const missing = portraitProgressView({ characters: 4, with_portrait: 1, missing: 3, active: 0, failed: 1 })
  assert.equal(missing.canQueue, true)
  assert.equal(missing.text, 'Faltam 3 retratos de 4. 1 falhou na última tentativa.')
  assert.equal(missing.fraction, 0.25)
  const running = portraitProgressView({ characters: 4, with_portrait: 2, missing: 2, active: 2 })
  assert.equal(running.busy, true)
  assert.equal(running.canQueue, false)
  assert.equal(running.text, 'Gerando retratos: 2 de 4 prontos.')
  const done = portraitProgressView({ characters: 4, with_portrait: 4, missing: 0, active: 0 })
  assert.equal(done.fraction, 1)
  assert.equal(done.canQueue, false)
  assert.equal(portraitProgressView({ characters: 0 }).canQueue, false)
  assert.equal(portraitProgressView({ characters: 2, with_portrait: 1, missing: 1 }).text, 'Falta 1 retrato de 2.')
})

test('nome do arquivo baixado, marca aplicada e link da aventura', () => {
  assert.equal(downloadName({ ...items[0], id: 'abcdef123' }), 'costa-cinzenta-ada-no-cais-abcdef.png')
  assert.equal(downloadName({ id: 'x', kind: 'item' }, 'image/jpeg'), 'item-x.jpg')
  const next = applyMark(items, { id: 'b1', favorite: true, collections: ['Capas'] })
  assert.equal(next[1].favorite, true)
  assert.deepEqual(next[1].collections, ['Capas'])
  assert.equal(next[0].favorite, undefined)
  assert.equal(playLink(items[0]), '/play/a')
  assert.equal(playLink(null), '/')
})
