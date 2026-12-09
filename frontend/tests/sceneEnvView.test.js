import assert from 'node:assert/strict'
import test from 'node:test'
import { environmentLabel, feelingLevel, feelingText, feelingsGlance } from '../src/components/sceneEnvView.js'

test('hora e clima da cena em texto curto', () => {
  assert.equal(environmentLabel({ hour: 20, weather_label: 'Chuva' }), '20h · chuva')
  assert.equal(environmentLabel({ hour: 7, weather_label: '' }), '7h')
  assert.equal(environmentLabel(null), '')
})

test('ambiente malformado não quebra nem inventa hora', () => {
  assert.equal(environmentLabel({ hour: 0, weather_label: 'Calor forte' }), '0h · calor forte')
  assert.equal(environmentLabel({ weather_label: 'Neblina' }), 'neblina')
  assert.equal(environmentLabel({ hour: null, weather_label: null }), '')
  assert.equal(environmentLabel({ hour: 'tarde', weather_label: 42 }), '')
  assert.equal(environmentLabel({ hour: 31 }), '')
  assert.equal(environmentLabel({ hour: '9' }), '9h')
  assert.equal(environmentLabel('20h'), '')
  assert.equal(environmentLabel([]), '')
})

test('sentimento dominante vira frase', () => {
  assert.equal(feelingText({ label: 'Ressentimento', level: 'forte', toward_name: 'você' }), 'ressentimento forte por você')
  assert.equal(feelingText({ label: 'Tédio', level: 'leve', toward_name: '' }), 'tédio leve')
  assert.equal(feelingText(null), '')
})

test('sentimento sem rótulo ou com nível estranho', () => {
  assert.equal(feelingText({ label: '', level: 'forte' }), '')
  assert.equal(feelingText({ level: 'forte', toward_name: 'você' }), '')
  assert.equal(feelingText({ label: 'Medo', level: 'absurdo' }), 'medo')
  assert.equal(feelingText({ label: 'Medo', intensity: 80 }), 'medo forte')
  assert.equal(feelingText({ label: 'Medo', level: 'leve', toward_name: 7 }), 'medo leve')
  assert.equal(feelingText('medo'), '')
})

test('nível usa o mesmo corte do backend', () => {
  assert.equal(feelingLevel(70), 'forte')
  assert.equal(feelingLevel(69), 'moderado')
  assert.equal(feelingLevel(35), 'moderado')
  assert.equal(feelingLevel(34), 'leve')
  assert.equal(feelingLevel(500), 'forte')
  assert.equal(feelingLevel('x'), '')
})

test('ficha mostra os três sentimentos mais fortes e ignora lixo', () => {
  const sheet = { feelings: [
    { label: 'Medo', intensity: 20, toward: 'player' },
    { label: 'Raiva', intensity: 90, toward: 'c2' },
    'lixo',
    { label: 'Culpa', intensity: 60, toward: null },
    { label: 'Alegria', intensity: 40, toward: 'player' },
  ] }
  const got = feelingsGlance(sheet, { c2: 'Nara' })
  assert.deepEqual(got.map((f) => f.text), ['raiva forte por Nara', 'culpa moderado', 'alegria moderado por você'])
  assert.deepEqual(got[0], { label: 'Raiva', level: 'forte', towardName: 'Nara', text: 'raiva forte por Nara' })
})

test('ficha vazia ou malformada não tem sentimentos', () => {
  assert.deepEqual(feelingsGlance(null), [])
  assert.deepEqual(feelingsGlance({}), [])
  assert.deepEqual(feelingsGlance({ feelings: 'raiva' }), [])
  assert.deepEqual(feelingsGlance({ feelings: [null, 3, { label: 'Raiva' }, { intensity: 50 }, { label: 'Medo', intensity: 0 }] }), [])
})

test('alvo desconhecido fica sem nome e mapa nulo não quebra', () => {
  const got = feelingsGlance({ feelings: [{ label: 'Medo', intensity: 50, toward: 'c9' }, { label: 'Raiva', intensity: 80, toward: 'player' }] }, null)
  assert.deepEqual(got.map((f) => f.text), ['raiva forte por você', 'medo moderado'])
  assert.equal(got[1].towardName, '')
})
