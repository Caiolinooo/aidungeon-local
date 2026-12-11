import test from 'node:test'
import assert from 'node:assert/strict'
import {
  cardText, clampRange, downloadName, imageIds, lastTurns, rangeLabel, sceneLines, shareUrl,
  wrapText,
} from '../src/components/sharedSceneView.js'

const measure = (text) => text.length * 10

test('range stays inside the adventure and the server limit', () => {
  assert.deepEqual(clampRange(3, 7, 0, 20), { from: 3, to: 7 })
  assert.deepEqual(clampRange(9, 2, 0, 20), { from: 2, to: 9 })
  assert.deepEqual(clampRange(-5, 99, 1, 20), { from: 1, to: 20 })
  assert.deepEqual(clampRange(0, 100, 0, 100, 60), { from: 41, to: 100 })
  assert.deepEqual(lastTurns(5, 0, 12), { from: 8, to: 12 })
  assert.deepEqual(lastTurns(10, 0, 3), { from: 0, to: 3 })
  assert.equal(rangeLabel(4, 4), 'Turno 4')
  assert.equal(rangeLabel(3, 7), 'Turnos 3 a 7 (5 turnos)')
})

test('beats become paragraph lines and carry the scene image forward', () => {
  const lines = sceneLines([
    { seq: 1, kind: 'player', speaker: 'Ilda', text: 'sobe a escada', image_id: null },
    { seq: 2, kind: 'narration', speaker: 'Narrador', text: 'A escada range.\n\nUma luz.', image_id: 'img2' },
    { seq: 3, kind: 'narration', speaker: 'Narrador', text: 'Silêncio.', image_id: null },
    { seq: 4, kind: 'narration', speaker: 'Narrador', text: 'Outro lugar.', image_id: 'img4' },
  ])
  assert.deepEqual(lines.map((line) => [line.key, line.text, line.imageId, line.showSpeaker]), [
    ['1:0', 'sobe a escada', 'img2', true],   // antes da primeira imagem: usa a primeira do trecho
    ['2:0', 'A escada range.', 'img2', true],
    ['2:1', 'Uma luz.', 'img2', false],
    ['3:0', 'Silêncio.', 'img2', true],
    ['4:0', 'Outro lugar.', 'img4', true],
  ])
  assert.deepEqual(imageIds([{ image_id: 'a' }, { image_id: null }, { image_id: 'a' }, { image_id: 'b' }]), ['a', 'b'])
  assert.deepEqual(sceneLines([{ seq: 1, kind: 'narration', text: '  ' }]), [])
})

test('text wraps by measured width and the card cuts with an ellipsis', () => {
  assert.deepEqual(wrapText('um dois tres quatro', 80, measure), ['um dois', 'tres', 'quatro'])
  assert.deepEqual(wrapText('', 80, measure), [])
  const lines = [
    { kind: 'player', speaker: 'Ilda', text: 'abre a porta' },
    { kind: 'narration', text: 'A porta range devagar e cede.' },
  ]
  const full = cardText(lines, { maxWidth: 200, maxLines: 10, measure })
  assert.deepEqual(full.map((row) => row.text),
    ['Ilda: abre a porta', '', 'A porta range', 'devagar e cede.'])
  assert.equal(full[0].player, true)
  const cut = cardText(lines, { maxWidth: 200, maxLines: 3, measure })
  assert.deepEqual(cut.map((row) => row.text), ['Ilda: abre a porta', '', 'A porta range…'])
})

test('share link and file name', () => {
  assert.equal(shareUrl('https://jogo.local/', '/c/abc'), 'https://jogo.local/c/abc')
  assert.equal(downloadName('A Escada do Farol!'), 'a-escada-do-farol.png')
  assert.equal(downloadName('Ação & Coração'), 'acao-coracao.png')
  assert.equal(downloadName(''), 'cena.png')
})
