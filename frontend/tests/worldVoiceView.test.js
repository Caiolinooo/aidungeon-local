import assert from 'node:assert/strict'
import test from 'node:test'
import {
  chosenVoice,
  emptyFilterText,
  filterVoices,
  isChosen,
  linkedVoiceId,
  tagGroups,
  toggleTag,
  voiceSpeed,
  voiceTitle,
} from '../src/components/worldVoiceView.js'

const GROUPS = {
  genero: ['feminina', 'masculina', 'neutra'],
  idade: ['criança', 'jovem', 'adulta', 'idosa'],
  tom: ['grave', 'aguda', 'suave', 'rouca', 'firme'],
}
const VOICES = [
  { id: 'capita', name: 'Capitã', voice: 'F2', speed: 0.9, tags: ['feminina', 'adulta', 'firme'] },
  { id: 'pescador', name: 'Velho pescador', voice: 'M3', speed: 1, tags: ['masculina', 'idosa', 'rouca', 'sotaque do cais'] },
  { id: 'eco', name: 'Eco', voice: 'F1', speed: 1, tags: [] },
]

test('filtros mostram só etiquetas que existem, por grupo', () => {
  assert.deepEqual(tagGroups(VOICES, GROUPS), [
    { id: 'genero', label: 'Gênero', tags: ['feminina', 'masculina'] },
    { id: 'idade', label: 'Idade', tags: ['adulta', 'idosa'] },
    { id: 'tom', label: 'Tom', tags: ['rouca', 'firme'] },
    { id: 'outras', label: 'Outras', tags: ['sotaque do cais'] },
  ])
  assert.deepEqual(tagGroups([VOICES[2]], GROUPS), [])
  assert.deepEqual(tagGroups(undefined, undefined), [])
})

test('marcar etiquetas estreita a lista; desmarcar volta', () => {
  let selected = toggleTag([], 'feminina')
  assert.deepEqual(filterVoices(VOICES, selected).map((voice) => voice.id), ['capita'])
  selected = toggleTag(selected, 'idosa')
  assert.deepEqual(filterVoices(VOICES, selected), [])
  assert.equal(emptyFilterText(selected), 'Nenhuma voz do mundo é feminina + idosa.')
  selected = toggleTag(selected, 'feminina')
  assert.deepEqual(filterVoices(VOICES, selected).map((voice) => voice.id), ['pescador'])
  assert.equal(filterVoices(VOICES, []).length, 3)
  assert.deepEqual(filterVoices(null, ['x']), [])
})

test('a ficha em jogo guarda a voz; a do cenário guarda o id', () => {
  assert.equal(isChosen(VOICES[0], 'F2'), true)
  assert.equal(isChosen(VOICES[0], 'capita'), false)
  assert.equal(isChosen(VOICES[0], 'capita', 'id'), true)
  assert.equal(isChosen(VOICES[0], '', 'id'), false)
  assert.equal(chosenVoice(VOICES, 'M3').id, 'pescador')
  assert.equal(chosenVoice(VOICES, 'eco', 'id').name, 'Eco')
  assert.equal(chosenVoice(VOICES, 'X9'), null)
  assert.equal(voiceTitle(VOICES[0]), 'F2 · 0,9× · feminina, adulta, firme')
  assert.equal(voiceTitle(VOICES[2]), 'F1')
})

test('duas vozes do mundo na mesma voz do servidor: a ligação da ficha diz qual é e em que velocidade', () => {
  const cast = [
    { id: 'velho', name: 'Velho', voice: 'M1', speed: 0.8, tags: [] },
    { id: 'garoto', name: 'Garoto', voice: 'M1', speed: 1.3, tags: [] },
    { id: 'capita', name: 'Capitã', voice: 'F2', speed: 0.9, tags: [] },
  ]
  // Sem ligação, as duas aparecem marcadas (não dá para saber) e a fala sai em 1×.
  assert.deepEqual(cast.filter((voice) => isChosen(voice, 'M1')).map((voice) => voice.id), ['velho', 'garoto'])
  assert.equal(voiceSpeed(cast, 'M1'), 1)
  // Com a ligação, só a escolhida.
  const linked = linkedVoiceId(cast, 'M1', 'garoto')
  assert.equal(linked, 'garoto')
  assert.deepEqual(cast.filter((voice) => isChosen(voice, 'M1', 'voice', linked)).map((voice) => voice.id), ['garoto'])
  assert.equal(chosenVoice(cast, 'M1', 'voice', linked).id, 'garoto')
  assert.equal(voiceSpeed(cast, 'M1', 'garoto'), 1.3)
  assert.equal(voiceSpeed(cast, 'M1', 'velho'), 0.8)
  // Voz trocada à mão: a ligação antiga não vale; uma única voz do mundo naquele preset dá a velocidade.
  assert.equal(linkedVoiceId(cast, 'F2', 'garoto'), '')
  assert.equal(voiceSpeed(cast, 'F2', 'garoto'), 0.9)
  assert.equal(voiceSpeed(cast, 'M3', 'garoto'), 1)
  assert.equal(voiceSpeed(cast, ''), 1)
  assert.equal(voiceSpeed(null, 'M1'), 1)
})
