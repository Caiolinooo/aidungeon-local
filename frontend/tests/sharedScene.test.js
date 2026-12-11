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

// ------------------------------------------------ trecho de quem joga na mesa
import { PLAYER_RULES, canTogglePublic, shareLinkNote, shareScope } from '../src/components/sharedSceneView.js'

test('the dialog tells owner and player apart', () => {
  const owner = shareScope({ is_owner: true, can_share: true, can_public: true, last_seq: 9 })
  assert.equal(owner.owner, true)
  assert.equal(owner.canPublic, true)
  assert.match(owner.intro, /só os turnos escolhidos/)

  const player = shareScope({ is_owner: false, can_share: true, can_public: false, last_seq: 9 })
  assert.equal(player.owner, false)
  assert.equal(player.canShare, true)
  assert.equal(player.canPublic, false)
  assert.match(player.intro, /pelo menos uma ação sua/)
  assert.equal(player.blocked, '')

  const off = shareScope({ is_owner: false, can_share: false, can_public: false, last_seq: 9 })
  assert.equal(off.canShare, false)
  assert.match(off.blocked, /desligou/)

  const early = shareScope({ is_owner: false, can_share: true, last_seq: null })
  assert.equal(early.hasTurns, false)
  assert.match(early.empty, /desde que você entrou/)
  // Resposta de servidor antigo (sem os campos novos) continua valendo como dono.
  assert.equal(shareScope({ last_seq: 3 }).owner, true)
  assert.deepEqual(PLAYER_RULES.map((rule) => rule.value), ['off', 'accounts', 'public'])
})

test('each active link says who made it and whether it is paused', () => {
  const mine = { from_seq: 7, to_seq: 8, public: false, mine: true, created_by: 'Mira' }
  assert.equal(shareLinkNote(mine, { owner: false }), 'Turnos 7 a 8 (2 turnos) · só contas do servidor')
  const theirs = { from_seq: 7, to_seq: 7, public: true, mine: false, created_by: 'Mira' }
  assert.equal(shareLinkNote(theirs, { owner: true }), 'Turno 7 · público · por Mira')
  assert.equal(shareLinkNote({ ...theirs, paused: true }, { owner: true }),
    'Turno 7 · pausado pela regra da mesa · por Mira')

  assert.equal(canTogglePublic({ public: false, can_public: true }), true)
  assert.equal(canTogglePublic({ public: false, can_public: false }), false)
  assert.equal(canTogglePublic({ public: true, can_public: false }), true)   // dá para voltar a exigir login
  assert.equal(canTogglePublic({ public: true, can_public: true, paused: true }), false)
})
