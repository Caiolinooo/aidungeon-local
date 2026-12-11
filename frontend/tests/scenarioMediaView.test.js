import assert from 'node:assert/strict'
import test from 'node:test'
import {
  applyCardImage,
  cardKey,
  cardMediaKind,
  hasActive,
  jobForCard,
  jobStatusText,
  mediaErrorText,
  newlyDone,
  queueRows,
  queueSummary,
} from '../src/components/scenarioMediaView.js'
import { itemImageMessage, shouldPoll } from '../src/components/itemImageView.js'

const jobs = [
  { id: 'j3', ref: 'porto cinzento', status: 'running', created_at: '3', payload: { title: 'Porto Cinzento', kind: 'location' } },
  { id: 'j2', ref: 'ada vane', status: 'pending', created_at: '2', payload: { title: 'Ada Vane', kind: 'portrait' } },
  { id: 'j1', ref: 'ada vane', status: 'canceled', error: 'superseded', created_at: '1', payload: { title: 'Ada Vane' } },
  { id: 'j0', ref: 'bram', status: 'error', error: 'sem placa', created_at: '0', payload: { title: 'Bram' } },
]

test('só personagem e lugar recebem arte; a chave ignora acento e espaço', () => {
  assert.equal(cardMediaKind('character'), 'portrait')
  assert.equal(cardMediaKind(' Personagem '), 'portrait')
  assert.equal(cardMediaKind('Lugar'), 'location')
  assert.equal(cardMediaKind('Região'), 'location')
  assert.equal(cardMediaKind('faction'), '')
  assert.equal(cardMediaKind(''), '')
  assert.equal(cardKey('  Capitã   Ada '), 'capita ada')
})

test('pedido da ficha: o ativo vence o antigo', () => {
  assert.equal(jobForCard(jobs, 'Ada  Vane').id, 'j2')
  assert.equal(jobForCard(jobs, 'Bram').id, 'j0')
  assert.equal(jobForCard(jobs, 'Ninguém'), null)
  assert.equal(jobForCard(jobs, ''), null)
  assert.equal(hasActive(jobs), true)
  assert.equal(hasActive([jobs[3]]), false)
})

test('fila visível: ativos primeiro, substituídos somem', () => {
  const rows = queueRows(jobs)
  assert.deepEqual(rows.map((row) => [row.id, row.kind, row.text, row.cancelable]), [
    ['j3', 'Local', 'pintando…', true],
    ['j2', 'Retrato', 'na fila', true],
    ['j0', 'Retrato', 'falhou: sem placa', false],
  ])
  assert.equal(queueSummary(jobs), '2 imagens na fila. Pode continuar editando.')
  assert.equal(queueSummary([jobs[1]]), '1 imagem na fila. Pode continuar editando.')
  assert.equal(queueSummary([]), 'Nenhuma imagem na fila.')
  assert.equal(jobStatusText({ status: 'done' }), 'pronta')
})

test('a imagem pronta volta para a ficha do formulário', () => {
  const after = [
    { ...jobs[0], status: 'done', result: { image: { id: 'img-1' } } },
    jobs[1],
    { id: 'old', status: 'done', result: { image: { id: 'img-0' } } },
  ]
  // Só o que estava ativo e terminou agora; o que já chegou pronto não reaplica.
  assert.deepEqual(newlyDone(jobs, after).map((job) => job.id), ['j3'])
  assert.deepEqual(newlyDone([], after), [])

  const cards = [{ title: 'Porto Cinzento', type: 'location' }, { title: 'Ada Vane' }]
  const next = applyCardImage(cards, 'porto  cinzento', 'img-1')
  assert.equal(next[0].image_id, 'img-1')
  assert.equal(next[1], cards[1])
  assert.equal(applyCardImage(next, 'Porto Cinzento', 'img-1'), next)
  assert.equal(applyCardImage(cards, 'Sumiu', 'img-1'), cards)
  const cleared = applyCardImage(next, 'Porto Cinzento', '')
  assert.equal('image_id' in cleared[0], false)
})

test('mensagens de erro e da arte de item', () => {
  assert.match(mediaErrorText({ code: 'image_disabled' }), /desligada/)
  assert.match(mediaErrorText({ code: 'invalid_image' }), /JPEG/)
  assert.equal(mediaErrorText({ message: 'x' }), 'x')
  assert.match(itemImageMessage({ status: 'pending' }, 'Pão'), /Pintando a arte de Pão/)
  assert.equal(itemImageMessage({ status: 'ready' }, 'Pão'), 'Arte de Pão atualizada.')
  assert.match(itemImageMessage({ error: { code: 'image_too_large' } }, 'Pão'), /8 MB/)
  assert.equal(shouldPoll({ status: 'pending' }), true)
  assert.equal(shouldPoll({ status: 'ready' }), false)
})
