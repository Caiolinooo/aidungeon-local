import assert from 'node:assert/strict'
import test from 'node:test'
import {
  canAdd, clampVoiceSpeed, cleanTags, countText, isDirty, MAX_VOICES, newRow, parseTags, patchRow, payload,
  removeRow, rowId, rowProblems, rowsFromVoices, sampleDescription, serverVoiceOptions, speedText, tagChoices,
  toggleRowTag, voiceIdFor,
} from '../src/components/worldVoicesEditorView.js'

const VOICES = [
  { id: 'capita', name: 'Capitã do porto', voice: 'F2', speed: 0.9, tags: ['feminina', 'firme'], voyage_id: 'ab12cd34' },
  { id: 'velho', name: 'Velho', voice: 'M1', speed: 0.8, tags: [] },
]
const OPTIONS = [{ id: 'M1', name: 'M1' }, { id: 'F2', name: 'F2' }, { id: 'cv_ada', name: 'Ada (clone)' }]

test('o id de uma voz nova sai do nome, como no servidor', () => {
  assert.equal(voiceIdFor('Capitã do Porto'), 'capita-do-porto')
  assert.equal(voiceIdFor('  Velho  pescador!! '), 'velho-pescador')
  assert.equal(voiceIdFor('***'), '')
  assert.equal(voiceIdFor('x'.repeat(60)).length, 40)
})

test('velocidade fica entre 0,5× e 2× e aparece com vírgula', () => {
  assert.equal(clampVoiceSpeed(9), 2)
  assert.equal(clampVoiceSpeed(0.1), 0.5)
  assert.equal(clampVoiceSpeed('abc'), 1)
  assert.equal(clampVoiceSpeed(0.849), 0.85)
  assert.equal(speedText(0.8), '0,8×')
  assert.equal(speedText(1), '1×')
})

test('etiquetas: texto livre vira lista curta, sem repetir, e os chips ligam e desligam', () => {
  assert.deepEqual(parseTags('Feminina, idosa;  Rouca ,feminina,,'), ['feminina', 'idosa', 'rouca'])
  assert.equal(parseTags('a,b,c,d,e,f,g,h,i,j').length, 8)
  assert.equal(cleanTags(['x'.repeat(40)])[0].length, 24)
  assert.deepEqual(toggleRowTag(['feminina'], 'idosa'), ['feminina', 'idosa'])
  assert.deepEqual(toggleRowTag(['feminina', 'idosa'], 'feminina'), ['idosa'])
  const groups = { genero: ['feminina', 'masculina'], idade: ['idosa'], tom: ['rouca'] }
  assert.deepEqual(tagChoices(groups, ['idosa', 'sotaque do cais']),
    ['feminina', 'masculina', 'idosa', 'rouca', 'sotaque do cais'])
})

test('o formulário devolve ao servidor o que recebeu, com id e id de origem', () => {
  const rows = rowsFromVoices(VOICES)
  assert.equal(new Set(rows.map((row) => row.key)).size, 2)
  assert.deepEqual(payload(rows), [
    { name: 'Capitã do porto', voice: 'F2', speed: 0.9, tags: ['feminina', 'firme'], id: 'capita', voyage_id: 'ab12cd34' },
    { name: 'Velho', voice: 'M1', speed: 0.8, tags: [], id: 'velho' },
  ])
  assert.equal(isDirty(rows, rowsFromVoices(VOICES)), false)
})

test('adicionar, renomear, trocar a voz, a velocidade e remover deixam o formulário alterado', () => {
  const saved = rowsFromVoices(VOICES)
  let rows = rowsFromVoices(VOICES)
  rows = patchRow(rows, rows[0].key, { name: 'Capitã Ada' })
  // Renomear não troca o id: as fichas que apontam para a voz continuam ligadas.
  assert.equal(rowId(rows[0]), 'capita')
  assert.equal(isDirty(rows, saved), true)
  rows = patchRow(rows, rows[1].key, { voice: 'cv_ada', speed: 1.3 })
  const added = newRow(OPTIONS)
  assert.equal(added.voice, 'M1')
  assert.equal(added.speed, 1)
  rows = [...rows, { ...added, name: 'Garoto Tito' }]
  assert.deepEqual(payload(rows).map((row) => [row.id, row.name, row.voice, row.speed]), [
    ['capita', 'Capitã Ada', 'F2', 0.9],
    ['velho', 'Velho', 'cv_ada', 1.3],
    [undefined, 'Garoto Tito', 'M1', 1],
  ])
  assert.equal(rowId(rows[2]), 'garoto-tito')
  rows = removeRow(rows, rows[0].key)
  assert.deepEqual(rows.map((row) => row.name), ['Velho', 'Garoto Tito'])
  assert.equal(isDirty(rows, saved), true)
})

test('o que falta aparece na linha e trava o salvar', () => {
  const rows = rowsFromVoices(VOICES)
  assert.deepEqual(rowProblems(rows), {})
  const nameless = { ...newRow(OPTIONS) }
  const symbols = { ...newRow(OPTIONS), name: '***' }
  const voiceless = { ...newRow([]), name: 'Eco' }
  const repeated = { ...newRow(OPTIONS), name: 'velho' }
  const problems = rowProblems([...rows, nameless, symbols, voiceless, repeated])
  assert.equal(problems[nameless.key], 'Dê um nome à voz.')
  assert.equal(problems[symbols.key], 'Use letras ou números no nome.')
  assert.equal(problems[voiceless.key], 'Escolha a voz do servidor.')
  assert.equal(problems[repeated.key], 'Já existe uma voz chamada assim (Velho).')
  assert.equal(Object.keys(problems).length, 4)
})

test('limite de vozes, contagem e voz gravada que o servidor não tem mais', () => {
  assert.equal(canAdd(new Array(MAX_VOICES - 1).fill({})), true)
  assert.equal(canAdd(new Array(MAX_VOICES).fill({})), false)
  assert.equal(countText([]), 'Nenhuma voz declarada.')
  assert.equal(countText([{}]), '1 voz')
  assert.equal(countText([{}, {}]), '2 vozes')
  assert.deepEqual(serverVoiceOptions(OPTIONS, 'F2').map((item) => item.id), ['M1', 'F2', 'cv_ada'])
  const gone = serverVoiceOptions(OPTIONS, 'cv_sumida')
  assert.equal(gone.length, 4)
  assert.equal(gone[3].missing, true)
  assert.match(gone[3].name, /não está no servidor de voz/)
  assert.match(sampleDescription({ name: 'Velho' }), /Eu sou Velho/)
  assert.equal(sampleDescription({ name: ' ' }), '')
})
