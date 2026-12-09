import assert from 'node:assert/strict'
import test from 'node:test'
import { api } from '../src/api.js'

test('catálogo usa a sessão e só envia origem das memórias quando escolhida', async (t) => {
  const requests = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    requests.push({
      url: String(url), method: options.method, auth: options.headers.Authorization,
      body: options.body ? JSON.parse(options.body) : undefined,
    })
    return Response.json(requests.length === 1 ? [] : { id: 'card-id' })
  })
  const storage = globalThis.localStorage
  globalThis.localStorage = { getItem: () => 'token-de-teste' }
  t.after(() => {
    if (storage) globalThis.localStorage = storage
    else delete globalThis.localStorage
  })

  const source = { name: 'Lia', brief: 'Cartógrafa', voice: 'F1', public_figure: false,
    references: [], prepare: false, source_adventure_id: 'porto', source_card_id: 'npc1' }
  await api.listCharacterCatalog()
  await api.createCatalogCharacter(source)
  await api.updateCatalogCharacter('npc/Lia', { auto_prepare: false })
  await api.prepareCatalogCharacter('npc/Lia')
  await api.castCatalogCharacter('floresta/2', 'npc/Lia')
  await api.castCatalogCharacter('montanha', 'npc/Lia', 'npc1')

  assert.deepEqual(requests.map((row) => [row.method, row.url, row.body]), [
    ['GET', '/api/character-catalog', undefined],
    ['POST', '/api/character-catalog', source],
    ['PATCH', '/api/character-catalog/npc%2FLia', { auto_prepare: false }],
    ['POST', '/api/character-catalog/npc%2FLia/prepare', undefined],
    ['POST', '/api/adventures/floresta%2F2/character-catalog/npc%2FLia/cast', {}],
    ['POST', '/api/adventures/montanha/character-catalog/npc%2FLia/cast', { memory_from_card_id: 'npc1' }],
  ])
  assert.ok(requests.every((row) => row.auth === 'Bearer token-de-teste'))
})
