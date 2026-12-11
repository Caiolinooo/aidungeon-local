import test from 'node:test'
import assert from 'node:assert/strict'
import {
  menuOpensUp, speakerCard, talkKey, talkTargets, turnMenuItems, turnTalkCards,
} from '../src/components/feedTalk.js'
import { proseBlocks } from '../src/prose.js'

const CARDS = [
  { id: 'p1', type: 'character', title: 'Caio', player_username: 'caio' },
  { id: 'n1', type: 'character', title: 'Vora, a Caçadora', sheet: '{"status":"alive"}' },
  { id: 'n2', type: 'character', title: 'Tomás Ferreiro', sheet: {} },
  { id: 'n3', type: 'character', title: 'Kaelen', sheet: '{"status":"dead"}' },
  { id: 'n4', type: 'character', title: 'Mira', sheet: { status: 'missing' } },
  { id: 'l1', type: 'location', title: 'Forja' },
  { id: 'p2', type: 'character', title: 'Ana', player_username: 'ana' },
]

test('só NPCs vivos e presentes entram: nem você, nem outro jogador, nem morto ou sumido', () => {
  const targets = talkTargets(CARDS, 'p1')
  assert.deepEqual(targets.map((card) => card.id), ['n1', 'n2'])
  assert.equal(talkKey(targets), 'n1:Vora, a Caçadora\u0000n2:Tomás Ferreiro')
  assert.deepEqual(talkTargets(null), [])
})

test('o nome de quem fala acha o card pelo nome antes da vírgula, sem acento nem caixa', () => {
  const targets = talkTargets(CARDS, 'p1')
  assert.equal(speakerCard('Vora', targets).id, 'n1')
  assert.equal(speakerCard('tomas ferreiro', targets).id, 'n2')
  assert.equal(speakerCard('Tomás', targets).id, 'n2')
  assert.equal(speakerCard('Kaelen', targets), null)
  assert.equal(speakerCard('Caio', targets), null)
  assert.equal(speakerCard('', targets), null)
})

test('primeiro nome ambíguo não vira botão', () => {
  const twins = [
    { id: 'a', type: 'character', title: 'Ana Lima' },
    { id: 'b', type: 'character', title: 'Ana Prado' },
  ]
  assert.equal(speakerCard('Ana', talkTargets(twins)), null)
})

test('menu do trecho: Copiar, Ouvir, Editar e Conversar com quem fala nele', () => {
  const targets = talkTargets(CARDS, 'p1')
  const text = 'A forja estala.\n\n— Não hoje — disse Vora.\n\nTomás: "Volte amanhã."\n\n— Eu avisei — repetiu Vora.'
  const blocks = proseBlocks(text, ['Caio', 'Vora, a Caçadora', 'Tomás Ferreiro'])
  const speaking = turnTalkCards(blocks, targets)
  assert.deepEqual(speaking.map((card) => card.id), ['n1', 'n2'])
  const items = turnMenuItems({ talkCards: speaking })
  assert.deepEqual(items.map((item) => item.label),
    ['Copiar', 'Ouvir', 'Editar', 'Conversar com Vora', 'Conversar com Tomás Ferreiro'])
  assert.equal(items[3].card.id, 'n1')
})

test('menu sem NPC falando fica só com as três ações; estados mudam o rótulo', () => {
  assert.deepEqual(turnMenuItems().map((item) => item.id), ['copy', 'listen', 'edit'])
  const busy = turnMenuItems({ narrating: true, canEdit: false })
  assert.equal(busy[1].label, 'Parar de ouvir')
  assert.equal(busy[2].disabled, true)
})

test('menu abre para cima só quando não cabe embaixo e há mais espaço em cima', () => {
  const bounds = { boundsTop: 100, boundsBottom: 600, count: 4 }
  assert.equal(menuOpensUp({ top: 150, bottom: 186, ...bounds }), false)
  assert.equal(menuOpensUp({ top: 500, bottom: 536, ...bounds }), true)
  // Área baixa demais para os dois lados: fica do lado com mais espaço.
  assert.equal(menuOpensUp({ top: 120, bottom: 156, boundsTop: 100, boundsBottom: 260, count: 4 }), false)
  assert.equal(menuOpensUp({}), false)
})
