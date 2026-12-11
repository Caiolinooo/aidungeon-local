import assert from 'node:assert/strict'
import test from 'node:test'
import {
  canGenerate,
  canRestore,
  chipLabel,
  finishedPainting,
  versionItems,
  versionsSummary,
} from '../src/components/sceneArtView.js'

const two = {
  current_id: 'b', previous_id: 'a', pending: false,
  versions: [{ id: 'b' }, { id: 'a' }],
}

test('versões numeradas da mais antiga (1) para a mais nova', () => {
  const items = versionItems(two)
  assert.deepEqual(items.map((item) => [item.id, item.number, item.current, item.previous]), [
    ['b', 2, true, false],
    ['a', 1, false, true],
  ])
  assert.equal(items[1].label, 'Versão 1')
  assert.deepEqual(versionItems(null), [])
})

test('resumo diz qual versão está na tela', () => {
  assert.equal(versionsSummary(two), 'Mostrando a versão 2 de 2.')
  assert.equal(versionsSummary({ ...two, current_id: 'a' }), 'Mostrando a versão 1 de 2.')
  assert.equal(versionsSummary({ versions: [{ id: 'a' }], current_id: 'a' }), 'Só existe esta versão.')
  assert.equal(versionsSummary({ versions: [] }), 'Esta cena ainda não tem pintura.')
  assert.equal(versionsSummary({ ...two, pending: true }), 'Pintando outra versão…')
})

test('voltar à anterior só com anterior guardada e sem pintura em curso', () => {
  assert.equal(canRestore(two), true)
  assert.equal(canRestore({ ...two, previous_id: '' }), false)
  assert.equal(canRestore({ ...two, pending: true }), false)
  assert.equal(canRestore(null), false)
})

test('gerar outra pede uma pintura existente e imagens ligadas', () => {
  assert.equal(canGenerate(two), true)
  assert.equal(canGenerate(two, { imagesEnabled: false }), false)
  assert.equal(canGenerate({ ...two, pending: true }), false)
  assert.equal(canGenerate({ versions: [] }), false)
})

test('rótulo do botão e fim da pintura', () => {
  assert.equal(chipLabel(null), 'Versões')
  assert.equal(chipLabel(two), 'Versões (2)')
  assert.equal(chipLabel({ ...two, pending: true }), 'Versões · pintando…')
  assert.equal(finishedPainting({ pending: true }, { pending: false }), true)
  assert.equal(finishedPainting({ pending: true }, { pending: true }), false)
  assert.equal(finishedPainting({ pending: false }, { pending: false }), false)
  assert.equal(finishedPainting(null, { pending: false }), false)
})
