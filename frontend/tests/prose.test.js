import test from 'node:test'
import assert from 'node:assert/strict'
import { proseBlocks } from '../src/prose.js'

const CAST = ['Vora, a Caçadora', 'Kaelen, o Artesão Augur', 'Unnamed man at the bench', 'Marina Teste']

test('narração comum fica como parágrafo', () => {
  assert.deepEqual(proseBlocks('Vora mantém a guarda.\n\nO raptor descansa.', CAST), [
    { kind: 'narration', text: 'Vora mantém a guarda.' },
    { kind: 'narration', text: 'O raptor descansa.' },
  ])
})

test('fala com aspas pega o nome de fora das aspas', () => {
  const [block] = proseBlocks('“Fique quieto, Kaelen”, sussurra Vora, sem tirar os olhos do bicho.', CAST)
  assert.equal(block.kind, 'dialogue')
  assert.equal(block.speaker, 'Vora')
})

test('travessão: o nome vem depois do segundo travessão', () => {
  const [block] = proseBlocks('— Não hoje, Marina — disse Kaelen, cruzando os braços.', CAST)
  assert.equal(block.kind, 'dialogue')
  assert.equal(block.speaker, 'Kaelen')
})

test('"Nome fala: “…”" vira fala com rótulo', () => {
  const [block] = proseBlocks('Marina responde: “Só preciso de água.”', CAST)
  assert.equal(block.kind, 'dialogue')
  assert.equal(block.speaker, 'Marina Teste')
  assert.equal(block.text, '“Só preciso de água.”')
})

test('fala sem nome conhecido fica sem rótulo; "Unnamed" não é nome', () => {
  const [block] = proseBlocks('“Quem vem lá?”, grita um guarda.', CAST)
  assert.deepEqual(block, { kind: 'dialogue', text: '“Quem vem lá?”, grita um guarda.', speaker: '' })
  const [other] = proseBlocks('“Saia”, resmunga o Unnamed sujeito.', CAST)
  assert.equal(other.speaker, '')
})

test('dois-pontos sem nome conhecido não vira fala', () => {
  const [block] = proseBlocks('Uma placa diz: “Fechado”.', CAST)
  assert.equal(block.kind, 'narration')
})

test('texto vazio não gera bloco', () => {
  assert.deepEqual(proseBlocks('', CAST), [])
  assert.deepEqual(proseBlocks(null, CAST), [])
})
