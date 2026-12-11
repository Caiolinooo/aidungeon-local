import assert from 'node:assert/strict'
import test from 'node:test'
import {
  castCardAction, castCardLabel, chatBlocks, chatKeySends,
  loadDraft, loadNovelSpot, resumeCursor, saveDraft, saveNovelSpot,
} from '../src/components/sceneTalk.js'

function memoryStorage() {
  const data = new Map()
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key),
    size: () => data.size,
  }
}

test('retrato de NPC abre conversa; o seu cartão abre a ficha; outro jogador, a ficha', () => {
  assert.equal(castCardAction({ id: 'me', type: 'character' }, 'me'), 'character')
  assert.equal(castCardAction({ id: 'npc', type: 'character' }, 'me'), 'talk')
  assert.equal(castCardAction({ id: 'p2', type: 'character', player_username: 'bia' }, 'me'), 'sheet')
  assert.equal(castCardAction({ id: 'loc', type: 'location' }, 'me'), 'sheet')
  assert.equal(castCardAction(null, 'me'), 'none')
})

test('rótulo acessível diz o que o clique faz', () => {
  assert.equal(castCardLabel({ title: 'Mara, a ferreira' }, 'talk'), 'Conversar com Mara, sem gastar turno')
  assert.equal(castCardLabel({ title: 'Tomé' }, 'character'), 'Tomé, você. Abrir sua ficha')
  assert.equal(castCardLabel({ title: '' }, 'sheet'), 'Sem título. Abrir a ficha')
})

test('linhas salvas viram blocos com o nome de quem fala', () => {
  const blocks = chatBlocks(['Tomé: Você viu o barco?\nMara: Vi, ao amanhecer.\nE voltou vazio.'], 'Mara')
  assert.deepEqual(blocks, [
    { speaker: 'Tomé', text: 'Você viu o barco?', npc: false },
    { speaker: 'Mara', text: 'Vi, ao amanhecer.\nE voltou vazio.', npc: true },
  ])
  assert.deepEqual(chatBlocks(['texto solto'], 'Mara'), [{ speaker: '', text: 'texto solto', npc: false }])
  assert.deepEqual(chatBlocks(null, 'Mara'), [])
})

test('Enter envia; Shift+Enter e composição não', () => {
  assert.equal(chatKeySends({ key: 'Enter' }), true)
  assert.equal(chatKeySends({ key: 'Enter', shiftKey: true }), false)
  assert.equal(chatKeySends({ key: 'Enter', isComposing: true }), false)
  assert.equal(chatKeySends({ key: 'Enter', keyCode: 229 }), false)
  assert.equal(chatKeySends({ key: 'a' }), false)
})

test('replay retoma no beat lembrado mesmo com turnos novos; senão, na cena atual', () => {
  const beats = [{ key: '1:a', seq: 1 }, { key: '2:b', seq: 2 }, { key: '3:c', seq: 3 }]
  assert.deepEqual(resumeCursor(null, beats), { index: 2, rejected: '' })
  assert.deepEqual(resumeCursor({ key: '2:b', seq: 2 }, beats), { index: 1, rejected: '' })
  const grown = [{ key: '0:z', seq: 0 }, ...beats]
  assert.deepEqual(resumeCursor({ key: '2:b', seq: 2 }, grown), { index: 2, rejected: '' })
  assert.deepEqual(resumeCursor({ key: 'gone', seq: 99 }, beats), { index: 2, rejected: '' })
  assert.deepEqual(resumeCursor({ key: 'x', seq: 1 }, beats), { index: 0, rejected: '' })
  assert.deepEqual(resumeCursor(null, []), { index: 0, rejected: '' })
})

test('posição do replay e rascunho ficam por aventura e somem quando vazios', () => {
  const store = memoryStorage()
  globalThis.localStorage = store
  try {
    saveNovelSpot('adv-1', { key: '2:b', seq: 2 })
    assert.deepEqual(loadNovelSpot('adv-1'), { seq: 2, key: '2:b' })
    assert.equal(loadNovelSpot('adv-2'), null)
    saveDraft('adv-1', 'abro a porta')
    assert.equal(loadDraft('adv-1'), 'abro a porta')
    assert.equal(loadDraft('adv-2'), '')
    saveDraft('adv-1', '')
    assert.equal(loadDraft('adv-1'), '')
    assert.equal(store.size(), 1)
  } finally {
    delete globalThis.localStorage
  }
})

test('sem armazenamento (ou armazenamento que lança) o jogo segue sem lembrar', () => {
  assert.equal(loadDraft('adv-1'), '')
  globalThis.localStorage = { getItem() { throw new Error('blocked') }, setItem() { throw new Error('blocked') }, removeItem() {} }
  try {
    saveDraft('adv-1', 'x')
    saveNovelSpot('adv-1', { key: 'k', seq: 1 })
    assert.equal(loadDraft('adv-1'), '')
    assert.equal(loadNovelSpot('adv-1'), null)
  } finally {
    delete globalThis.localStorage
  }
})

test('NPC morto ou sumido abre a ficha, não a conversa (o servidor recusaria)', () => {
  assert.equal(castCardAction({ id: 'n', type: 'character', sheet: '{"status":"dead"}' }, 'me'), 'sheet')
  assert.equal(castCardAction({ id: 'n', type: 'character', sheet: { status: 'missing' } }, 'me'), 'sheet')
  assert.equal(castCardAction({ id: 'n', type: 'character', sheet: '{"status":"injured"}' }, 'me'), 'talk')
  assert.equal(castCardAction({ id: 'n', type: 'character', sheet: 'não é json' }, 'me'), 'talk')
})

test('sem o id da sua ficha, o cartão de um jogador não é "você"', () => {
  assert.equal(castCardAction({ id: 'p', type: 'character', player_username: 'qa' }, ''), 'sheet')
})

test('NPC morto ou sumido: a ficha diz por que não dá para conversar', async () => {
  const { castCardAction, silentReason } = await import('../src/components/sceneTalk.js')
  const dead = { id: 'n1', type: 'character', title: 'Kaelen', sheet: '{"status":"dead"}' }
  const missing = { id: 'n2', type: 'character', title: 'Mira', sheet: { status: 'missing' } }
  const alive = { id: 'n3', type: 'character', title: 'Vora', sheet: '{"status":"injured"}' }
  assert.equal(castCardAction(dead), 'sheet')
  assert.equal(silentReason(dead), 'morto')
  assert.equal(castCardAction(missing), 'sheet')
  assert.equal(silentReason(missing), 'sumido')
  assert.equal(castCardAction(alive), 'talk')
  assert.equal(silentReason(alive), '')
  assert.equal(silentReason(null), '')
})
