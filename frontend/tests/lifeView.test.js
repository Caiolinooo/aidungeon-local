import assert from 'node:assert/strict'
import test from 'node:test'
import { DESIRE_LABEL, NEED_LABEL, bodyGlance, clockLabel, desireText, newsItems } from '../src/components/lifeView.js'

const EMPTY_BODY = { chips: [], warnings: [], nature: '' }

test('rótulos cobrem as sete necessidades e os tipos de desejo do contrato', () => {
  assert.deepEqual(Object.keys(NEED_LABEL), ['fome', 'sede', 'energia', 'higiene', 'social', 'diversao', 'bexiga'])
  assert.equal(NEED_LABEL.diversao, 'Diversão')
  assert.deepEqual(Object.keys(DESIRE_LABEL), [
    'riqueza', 'status', 'amor', 'vinganca', 'seguranca', 'conhecimento', 'fe',
    'liberdade', 'proteger', 'fama', 'pertencer', 'sangue',
  ])
  assert.equal(DESIRE_LABEL.vinganca, 'Vingança')
  assert.equal(DESIRE_LABEL.fe, 'Fé')
})

test('corpo vira chips por gravidade, avisos e natureza', () => {
  const got = bodyGlance({
    stages: [
      { need: 'higiene', stage: 'leve', label: '' },
      { need: 'sede', stage: 'critico', label: 'Desidratando' },
      { need: 'fome', stage: 'forte', label: 'Faminto' },
    ],
    warnings: ['Você está desidratando: 1 dia sem beber.'],
    nature: 'Vampiro: só sangue; fraco ao sol',
  })
  assert.deepEqual(got.chips, [
    { need: 'sede', label: 'Desidratando', tone: 'danger' },
    { need: 'fome', label: 'Faminto', tone: 'warn' },
    { need: 'higiene', label: 'Higiene', tone: 'muted' },
  ])
  assert.deepEqual(got.warnings, ['Você está desidratando: 1 dia sem beber.'])
  assert.equal(got.nature, 'Vampiro: só sangue; fraco ao sol')
})

test('corpo nulo ou malformado vira vazio', () => {
  assert.deepEqual(bodyGlance(null), EMPTY_BODY)
  assert.deepEqual(bodyGlance('fome'), EMPTY_BODY)
  assert.deepEqual(bodyGlance({ stages: 'x', warnings: 'y', nature: 3 }), EMPTY_BODY)
  const got = bodyGlance({
    stages: [null, 'sede', { need: 'fome', stage: 'ok', label: 'Ok' }, { need: 'sede', stage: 'péssimo', label: 'X' },
      { stage: 'forte', label: 'Sem necessidade' }, { need: 'lua', stage: 'forte' }],
    warnings: [null, 3, '  ', ' Sem comer há 4 dias: você está desnutrido. ', 'Sem comer há 4 dias: você está desnutrido.'],
    nature: '   ',
  })
  assert.deepEqual(got.chips, [])
  assert.deepEqual(got.warnings, ['Sem comer há 4 dias: você está desnutrido.'])
  assert.equal(got.nature, '')
})

test('desejo em uma linha com alvo e progresso', () => {
  assert.equal(desireText({ kind: 'vinganca', target_name: 'Tomás', progress: 40 }), 'Vingança contra Tomás · 40%')
  assert.equal(desireText({ kind: 'amor', target_name: 'Nara', progress: 0 }), 'Amor por Nara · 0%')
  assert.equal(desireText({ kind: 'proteger', target_name: 'Lia', progress: 12.6 }), 'Proteger Lia · 13%')
  assert.equal(desireText({ kind: 'riqueza', target_name: '', progress: 150 }), 'Riqueza · 100%')
  assert.equal(desireText({ kind: 'vinganca', target: 'player', target_name: '', progress: 5 }), 'Vingança contra você · 5%')
  assert.equal(desireText({ kind: 'fama', target_name: 'Tomás', progress: 10 }), 'Fama (Tomás) · 10%')
})

test('desejo nulo, desconhecido ou sem progresso', () => {
  assert.equal(desireText(null), '')
  assert.equal(desireText('vinganca'), '')
  assert.equal(desireText({ kind: 'nada' }), '')
  assert.equal(desireText({ kind: 'nada', label: 'Achar o irmão', progress: 30 }), 'Achar o irmão · 30%')
  assert.equal(desireText({ kind: 'status', progress: 'muito' }), 'Status')
  assert.equal(desireText({ kind: 'conhecimento', target_name: 42, progress: -5 }), 'Conhecimento · 0%')
})

test('notícias: novas primeiro, no máximo 8, sem lixo', () => {
  const news = [
    { id: 'e1', day: 1, clock: '08:00', text: 'velha 1', importance: 2, new: false },
    { id: 'e2', day: 2, clock: '09:00', text: 'nova 1', importance: 4, new: true },
    null,
    { id: 'e3', text: '' },
    'texto solto',
    { id: 'e4', day: 2, clock: '10:00', text: 'velha 2', importance: 9, new: false },
    { id: 'e5', day: 3, clock: '11:00', text: 'nova 2', importance: 3, new: true },
  ]
  const got = newsItems(news)
  assert.deepEqual(got.map((n) => n.text), ['nova 1', 'nova 2', 'velha 1', 'velha 2'])
  assert.deepEqual(got[0], { id: 'e2', day: 2, clock: '09:00', text: 'nova 1', importance: 4, new: true })
  assert.equal(got[3].importance, 5)
  const many = Array.from({ length: 12 }, (_, i) => ({ id: `e${i}`, day: 1, clock: '08:00', text: `n${i}`, importance: 1, new: i >= 10 }))
  const cut = newsItems(many)
  assert.equal(cut.length, 8)
  assert.deepEqual(cut.slice(0, 3).map((n) => n.text), ['n10', 'n11', 'n0'])
})

test('notícias nulas ou malformadas', () => {
  assert.deepEqual(newsItems(null), [])
  assert.deepEqual(newsItems({ text: 'x' }), [])
  const [only] = newsItems([{ text: ' Boato. ', day: 'x', clock: 5, importance: 'alta', new: 'sim' }])
  assert.deepEqual(only, { id: 'n0', day: null, clock: '', text: 'Boato.', importance: 1, new: false })
  assert.equal(newsItems([null, { id: { x: 1 }, text: 'a' }, { id: 7, text: 'b' }])[0].id, 'n1')
  assert.equal(newsItems([{ id: 7, text: 'b' }])[0].id, '7')
})

test('relógio em texto curto', () => {
  assert.equal(clockLabel({ day: 3, clock: '20:15', hour: 20, weather: 'chuva', weather_label: 'Chuva' }), 'Dia 3 · 20:15 · chuva')
  assert.equal(clockLabel({ day: 1, clock: '07:00', weather_label: '' }), 'Dia 1 · 07:00')
  assert.equal(clockLabel({ day: 2, clock: 'meio-dia', weather_label: 'Calor forte' }), 'Dia 2 · calor forte')
  assert.equal(clockLabel({ day: 0, clock: '07:00' }), '07:00')
  assert.equal(clockLabel(null), '')
  assert.equal(clockLabel('Dia 3'), '')
  assert.equal(clockLabel({}), '')
})
