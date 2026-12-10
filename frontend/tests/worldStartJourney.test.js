import assert from 'node:assert/strict'
import test from 'node:test'
import {
  adventurePayload, heroPayload, journeySteps, journeySummary, startIdForPayload,
} from '../src/components/worldStartJourney.js'

const full = {
  id: 's1',
  story_starts: [{ id: 'a', title: 'Porto', text: 'x' }, { id: 'b', title: 'Mina', text: 'y' }],
  world_summary: {
    mode_options: [{ id: 'hard', name: 'Difícil' }],
    premade: [{ name: 'Lia', description: 'Batedora' }],
    custom_allowed: true,
  },
}

test('etapas na ordem do Voyage: Modo, Começo, Personagem, Pronto', () => {
  assert.deepEqual(journeySteps(full), ['mode', 'start', 'character', 'ready'])
})

test('mundo simples pula etapas vazias e mantém o clique final explícito', () => {
  assert.deepEqual(journeySteps({ opening_text: 'Era uma vez' }), ['ready'])
  assert.deepEqual(journeySteps({}), ['ready'])
  assert.deepEqual(journeySteps({ story_starts: [{ id: 'a', title: 'A', text: 'x' }], world_summary: { custom_allowed: true } }),
    ['character', 'ready'])
  // Sem prontos e sem criação livre não há o que escolher.
  assert.deepEqual(journeySteps({ world_summary: { custom_allowed: false, premade: [] } }), ['ready'])
  assert.deepEqual(journeySteps({ world_summary: { custom_allowed: false, premade: [{ name: 'Ze' }] } }), ['character', 'ready'])
})

test('mundo nativo: scenario_id, modo, pronto e início escolhido', () => {
  const body = adventurePayload({
    kind: 'scenario', source: full, id: 's1',
    hero: { initial_mode: 'hard', premade_name: 'Lia', character_name: 'sobra', character_background: 'sobra' },
    startId: 'b',
  })
  assert.deepEqual(body, { scenario_id: 's1', initial_mode: 'hard', premade_name: 'Lia', start_id: 'b' })
  assert.equal('publication_id' in body, false)
})

test('publicação: publication_id + versão do snapshot, nunca scenario_id', () => {
  const snapshot = { ...full, id: 'apagado' }
  const body = adventurePayload({
    kind: 'publication', source: snapshot, id: 'p1', version: 3,
    hero: { character_name: '  Rui ', character_background: 'Ferreiro' }, startId: 'a',
  })
  assert.deepEqual(body, {
    publication_id: 'p1', character_name: 'Rui', character_background: 'Ferreiro', publication_version: 3, start_id: 'a',
  })
  assert.equal('scenario_id' in body, false)
})

test('início implícito (só opening_text) não manda id inventado pelo front', () => {
  assert.equal(startIdForPayload({ opening_text: 'x' }, 'start-123'), '')
  assert.equal(startIdForPayload(full, 'zz'), '')
  assert.equal(startIdForPayload(full, 'b'), 'b')
  const body = adventurePayload({ kind: 'scenario', source: { id: 's2', opening_text: 'x' }, id: 's2', hero: {}, startId: 'start-123' })
  assert.deepEqual(body, { scenario_id: 's2' })
})

test('respeita a permissão de criação: sem criação livre, nome digitado não vai', () => {
  const summary = { custom_allowed: false, premade: [{ name: 'Ze' }] }
  assert.deepEqual(heroPayload(summary, { character_name: 'Rui' }), {})
  assert.deepEqual(heroPayload(summary, { premade_name: 'Ze' }), { premade_name: 'Ze' })
  assert.deepEqual(heroPayload(summary, { premade_name: 'Fantasma' }), {})
  // Modo fora da lista do mundo e história sem nome ficam de fora.
  assert.deepEqual(heroPayload(full.world_summary, { initial_mode: 'x', character_background: 'b' }), {})
})

test('resumo final mostra o que foi escolhido em cada etapa', () => {
  const rows = journeySummary(full, { hero: { initial_mode: 'hard', character_name: 'Rui' }, startId: 'b' })
  assert.deepEqual(rows.map((r) => [r.step, r.value]), [['mode', 'Difícil'], ['start', 'Mina'], ['character', 'Rui']])
  const plain = journeySummary(full, {})
  assert.deepEqual(plain.map((r) => r.value), ['Sugerido pelo autor', 'Porto', 'Criar durante a aventura'])
})
