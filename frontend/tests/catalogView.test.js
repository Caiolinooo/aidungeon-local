import test from 'node:test'
import assert from 'node:assert/strict'
import {
  activeFilterCount, cardBadges, cardStats, cleanRating, controlsPatch, coverSrc, listParams,
  parseTags, percent, previewItem, publicationPath, ratingLabel, ratingText, ratingsUpTo,
  timeAgo, toggleTag,
} from '../src/components/catalog/catalogView.js'

test('rating filter sends every rating up to the chosen one', () => {
  assert.equal(ratingsUpTo('livre'), 'livre')
  assert.equal(ratingsUpTo('16'), 'livre,12,16')
  assert.equal(ratingsUpTo('18'), '')
  assert.equal(ratingsUpTo(''), '')
  assert.equal(ratingLabel('12'), '12 anos')
  assert.equal(ratingLabel('x'), 'Livre')
})

test('filters become list parameters', () => {
  assert.deepEqual(listParams({
    q: '  "porto velho" neblina ', tags: ['mar', 'vela'], sort: 'plays', maxRating: '12',
    mods: true, bookmarked: false, following: true, author: ' Mira ',
  }), {
    q: '"porto velho" neblina', tags: 'mar,vela', sort: 'plays', rating: 'livre,12',
    author: 'Mira', mods: true, bookmarked: false, following: true,
  })
  assert.equal(listParams({ sort: 'hot' }).sort, 'new')
  assert.equal(activeFilterCount({}), 0)
  assert.equal(activeFilterCount({ q: 'a', tags: ['x'], mods: true, author: 'Mira', sort: 'likes' }), 4)
})

test('tags parse without repeats and toggle ignoring case', () => {
  assert.deepEqual(parseTags(' mar, Mar ,  alto  mar,, vela'), ['mar', 'alto mar', 'vela'])
  assert.deepEqual(toggleTag(['mar'], 'Vela'), ['mar', 'Vela'])
  assert.deepEqual(toggleTag(['mar', 'Vela'], 'vela'), ['mar'])
  assert.deepEqual(toggleTag(['mar'], '  '), ['mar'])
})

test('card shows rating, counts and state badges', () => {
  assert.equal(ratingText(4.5, 2), '4,5 ★ (2)')
  assert.equal(ratingText(null, 0), 'Sem notas')
  assert.deepEqual(cardStats({ play_count: 1, like_count: 3, remix_count: 0 }), ['1 partida', '3 curtidas'])
  assert.deepEqual(cardStats({ play_count: 0, like_count: 1, remix_count: 2 }),
    ['0 partidas', '1 curtida', '2 remixes'])
  assert.deepEqual(cardBadges({
    status: 'unpublished', visibility: 'unlisted', has_world: true, has_mods: true,
    content_rating: '16', remixable: false,
  }).map((badge) => badge.label),
  ['Despublicado', 'Só pelo link', 'Mundo', 'Com mods', '16 anos', 'Sem remix'])
  assert.deepEqual(cardBadges({ status: 'published', visibility: 'public', content_rating: 'livre', remixable: true }), [])
})

test('time ago in plain Portuguese', () => {
  const now = Date.parse('2026-12-11T12:00:00Z')
  assert.equal(timeAgo('2026-12-11T09:00:00Z', now), 'hoje')
  assert.equal(timeAgo('2026-12-10T09:00:00Z', now), 'ontem')
  assert.equal(timeAgo('2026-12-01T09:00:00Z', now), 'há 10 dias')
  assert.equal(timeAgo('2026-10-01T09:00:00Z', now), 'há 2 meses')
  assert.equal(timeAgo('2024-10-01T09:00:00Z', now), 'há 2 anos')
  assert.equal(timeAgo('', now), '')
  assert.equal(percent(1 / 3), '33%')
})

test('patch carries only the controls that changed', () => {
  const saved = { status: 'published', visibility: 'public', content_rating: 'livre', remixable: true, pinned: false, long_description: 'Texto.' }
  assert.deepEqual(controlsPatch(saved, { ...saved }), {})
  assert.deepEqual(controlsPatch(saved, {
    ...saved, visibility: 'unlisted', remixable: false, long_description: ' Texto. ',
  }), { visibility: 'unlisted', remixable: false })
  assert.deepEqual(controlsPatch(saved, { long_description: 'Outro', pinned: true }),
    { pinned: true, long_description: 'Outro' })
})

test('preview card mirrors the publish form', () => {
  const item = previewItem({
    title: '  Porto ', description: 'neblina', tags: 'mar, vela', cover_image: '',
    visibility: 'private', content_rating: '16', remixable: false,
  }, { owner: 'Mira', has_world: true })
  assert.equal(item.title, 'Porto')
  assert.deepEqual(item.tags, ['mar', 'vela'])
  assert.equal(item.visibility, 'private')
  assert.equal(item.remixable, false)
  assert.equal(item.owner, 'Mira')
  assert.equal(previewItem({}).title, 'Sem título')
  assert.deepEqual(cardBadges(item).map((badge) => badge.label), ['Privado', 'Mundo', '16 anos', 'Sem remix'])
})

test('covers accept only http and local paths; links are escaped', () => {
  assert.equal(coverSrc('https://x/y.png'), 'https://x/y.png')
  assert.equal(coverSrc('/api/images/1'), '/api/images/1')
  assert.equal(coverSrc('javascript:alert(1)'), '')
  assert.equal(publicationPath('a b'), '/catalog?pub=a%20b')
  assert.equal(cleanRating('4'), 4)
  assert.equal(cleanRating(6), 0)
  assert.equal(cleanRating(2.5), 0)
})
