import assert from 'node:assert/strict'
import test from 'node:test'
import {
  CUSTOM_START, CUSTOM_START_MAX, adventurePayload, customStartText, heroPayload, journeySteps,
  journeySummary, kitLabel, startIdForPayload, startTraits,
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

test('mundo simples pula Modo e Personagem; Começo fica para a abertura própria', () => {
  // A etapa Começo aparece sempre: mesmo com um único início dá para escrever a abertura.
  assert.deepEqual(journeySteps({ opening_text: 'Era uma vez' }), ['start', 'ready'])
  assert.deepEqual(journeySteps({}), ['start', 'ready'])
  assert.deepEqual(journeySteps({ story_starts: [{ id: 'a', title: 'A', text: 'x' }], world_summary: { custom_allowed: true } }),
    ['start', 'character', 'ready'])
  // Sem prontos e sem criação livre não há o que escolher.
  assert.deepEqual(journeySteps({ world_summary: { custom_allowed: false, premade: [] } }), ['start', 'ready'])
  assert.deepEqual(journeySteps({ world_summary: { custom_allowed: false, premade: [{ name: 'Ze' }] } }),
    ['start', 'character', 'ready'])
})

test('herói salvo abre a etapa Personagem onde o mundo aceita personagem próprio', () => {
  const heroes = [{ id: 'h1', name: 'Iara' }]
  assert.deepEqual(journeySteps({ opening_text: 'x' }, { heroes }), ['start', 'character', 'ready'])
  assert.deepEqual(journeySteps({ world_summary: { custom_allowed: false, premade: [] } }, { heroes }), ['start', 'ready'])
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

test('abertura escrita pelo anfitrião entra no lugar do início escolhido', () => {
  const body = adventurePayload({
    kind: 'scenario', source: full, id: 's1', hero: {}, startId: CUSTOM_START, customStart: '  Chove no porto.  ',
  })
  assert.deepEqual(body, { scenario_id: 's1', custom_start: 'Chove no porto.' })
  // Texto escrito mas outro início marcado: vale o início do mundo.
  assert.deepEqual(
    adventurePayload({ kind: 'scenario', source: full, id: 's1', hero: {}, startId: 'b', customStart: 'sobra' }),
    { scenario_id: 's1', start_id: 'b' })
  // "Minha abertura" marcada e vazia: o backend usa o início padrão.
  assert.deepEqual(
    adventurePayload({ kind: 'publication', source: full, id: 'p1', version: 2, hero: {}, startId: CUSTOM_START, customStart: '   ' }),
    { publication_id: 'p1', publication_version: 2 })
  assert.equal(customStartText(CUSTOM_START, 'a'.repeat(CUSTOM_START_MAX + 50)).length, CUSTOM_START_MAX)
  assert.equal(startIdForPayload(full, CUSTOM_START), '')
})

const classes = {
  ...full.world_summary,
  start_traits: [
    { name: 'Barqueira', category: 'Ofício', description: 'Conhece o rio.', items: [{ name: 'Remo', qty: 1 }, { name: 'Corda', qty: 2 }] },
    { name: 'Ferreiro', category: 'Ofício', items: [] },
  ],
}

test('classe do mundo vai com o personagem criado e mostra o kit inicial', () => {
  assert.deepEqual(startTraits(classes).map((t) => t.name), ['Barqueira', 'Ferreiro'])
  assert.deepEqual(startTraits({}), [])
  assert.equal(kitLabel(classes.start_traits[0]), 'Kit: Remo, Corda ×2')
  assert.equal(kitLabel(classes.start_traits[1]), '')
  assert.deepEqual(heroPayload(classes, { character_name: 'Iara', starting_trait: 'Barqueira' }),
    { character_name: 'Iara', starting_trait: 'Barqueira' })
  // Sem nome a classe ainda vai; classe fora da lista do mundo, não.
  assert.deepEqual(heroPayload(classes, { starting_trait: 'Ferreiro' }), { starting_trait: 'Ferreiro' })
  assert.deepEqual(heroPayload(classes, { character_name: 'Iara', starting_trait: 'Inventada' }), { character_name: 'Iara' })
  // Personagem pronto já traz a classe dele.
  assert.deepEqual(heroPayload(classes, { premade_name: 'Lia', starting_trait: 'Ferreiro' }), { premade_name: 'Lia' })
})

test('herói salvo: nível 1 por padrão, nível e itens só se o anfitrião marcar', () => {
  assert.deepEqual(heroPayload(classes, { hero_id: 'h1', character_name: 'sobra', starting_trait: 'Ferreiro' }), { hero_id: 'h1' })
  assert.deepEqual(heroPayload(classes, { hero_id: 'h1', hero_carry: true }), { hero_id: 'h1', hero_carry: true })
  assert.deepEqual(heroPayload(null, { hero_id: 'h1' }), { hero_id: 'h1' })
  // Mundo só de personagens prontos não aceita herói de fora.
  assert.deepEqual(heroPayload({ custom_allowed: false, premade: [{ name: 'Ze' }] }, { hero_id: 'h1' }), {})
  const body = adventurePayload({ kind: 'scenario', source: { id: 's9', opening_text: 'x' }, id: 's9', hero: { hero_id: 'h1' }, startId: '' })
  assert.deepEqual(body, { scenario_id: 's9', hero_id: 'h1' })
})

test('resumo final cita a abertura própria, a classe e o herói salvo', () => {
  const heroes = [{ id: 'h1', name: 'Iara do Cais' }]
  const source = { ...full, world_summary: classes }
  const own = journeySummary(source, { hero: { character_name: 'Rui', starting_trait: 'Ferreiro' }, startId: CUSTOM_START, customStart: 'Chove.' })
  assert.deepEqual(own.map((r) => r.value), ['Sugerido pelo autor', 'Abertura escrita por você', 'Rui · Ferreiro'])
  const saved = journeySummary(source, { hero: { hero_id: 'h1' }, startId: 'a', heroes })
  assert.equal(saved[2].value, 'Iara do Cais · nível 1')
  const carried = journeySummary(source, { hero: { hero_id: 'h1', hero_carry: true }, startId: 'a', heroes })
  assert.equal(carried[2].value, 'Iara do Cais · com nível e itens')
  const bare = journeySummary({}, {})
  assert.deepEqual(bare.map((r) => [r.step, r.value]), [['start', 'Sem abertura — você define a primeira cena']])
})
