import assert from 'node:assert/strict'
import test from 'node:test'

import { contentChips, movedOrder, previewSections, previewTitle } from '../src/components/modContents.js'

test('chips mostram alterações e remoções só quando existem', () => {
  assert.deepEqual(contentChips({ cards: 1, triggers: 2 }), ['2 gatilhos', '1 card'])
  assert.deepEqual(contentChips({ patches: 1, removals: 3 }), ['1 alteração', '3 remoções'])
})

test('prévia vira blocos: entra, muda, sai, sem destino e limite', () => {
  const sections = previewSections({
    adds: { cards: ['Taverna'], links: 2, triggers: ['t1'], replacements: ['Elara'], instructions: ['ai_instructions'], scripts: [] },
    changes: [{ kind: 'card', label: 'Ferreiro', fields: [
      { field: 'entry', before: 'Forja espadas.', after: 'Forja ferraduras.' },
      { field: 'pinned', before: false, after: true }] }],
    removes: [{ kind: 'card', label: 'Cais' }, { kind: 'world', label: 'items: Carta selada' }],
    dangling: [{ kind: 'target', label: 'character: Ninguém', reason: 'alvo não encontrado: nada a alterar' }],
    limits: [{ what: 'gatilhos', count: 140, max: 120 }],
  })
  assert.deepEqual(sections.map((section) => section.key), ['adds', 'changes', 'removes', 'dangling', 'limits'])
  assert.deepEqual(sections[0].lines, [
    'Ficha nova: Taverna', '2 rotas novas no mapa', '1 gatilho: t1', 'Troca de nomes: Elara', 'Muda instruções à IA'])
  assert.deepEqual(sections[1].lines, [
    'Ferreiro · texto: Forja espadas. → Forja ferraduras.', 'Ferreiro · fixado: não → sim'])
  assert.deepEqual(sections[2].lines, ['Ficha: Cais', 'items: Carta selada'])
  assert.deepEqual(sections[3].lines, ['character: Ninguém: alvo não encontrado: nada a alterar'])
  assert.deepEqual(sections[4].lines, ['gatilhos: 140 (máximo 120)'])
})

test('prévia sem efeito não tem blocos', () => {
  assert.deepEqual(previewSections(null), [])
  assert.deepEqual(previewSections({ adds: { cards: [], links: 0 }, changes: [], removes: [], dangling: [], limits: [] }), [])
})

test('título da prévia diz quando é troca de versão', () => {
  const mod = { title: 'Armas', version: 2 }
  assert.equal(previewTitle({ mod }), 'Armas v2')
  assert.equal(previewTitle({ mod, replaces: { version: 1 } }), 'Armas v2 (troca a v1)')
  assert.equal(previewTitle({ mod, already_applied: true }), 'Armas v2 já está aplicado')
})

test('mover na ordem respeita as pontas', () => {
  assert.deepEqual(movedOrder(['a', 'b', 'c'], 0, 1), ['b', 'a', 'c'])
  assert.deepEqual(movedOrder(['a', 'b', 'c'], 2, -1), ['a', 'c', 'b'])
  const same = ['a', 'b']
  assert.equal(movedOrder(same, 0, -1), same)
  assert.equal(movedOrder(same, 1, 1), same)
})

test('instruções por tarefa da IA aparecem no chip e na prévia', () => {
  assert.deepEqual(contentChips({ ai_tasks: 2 }), ['2 instruções por tarefa da IA'])
  const sections = previewSections({ adds: { ai_tasks: ['story', 'image.npc', 'nova'] } })
  assert.deepEqual(sections[0].lines, ['Orienta a IA em: narração, imagem de NPC, nova'])
})

test('ajustes do mundo aparecem com o nome da seção e o caminho da chave', () => {
  const sections = previewSections({
    changes: [
      { kind: 'world_setting', label: 'death', section: 'death', fields: [
        { field: 'respawn.local', before: 'Cais', after: 'Templo' },
        { field: 'respawn.novo', before: null, after: { fundo: 3 } }] },
      { kind: 'world_setting', label: 'narrator', section: 'narrator', fields: [
        { field: 'text', before: 'Seco.', after: 'Seco. Sem piadas.' }] },
      { kind: 'world_setting', label: 'nova', section: 'nova', fields: [{ field: 'text', before: null, after: true }] },
    ],
    removes: [
      { kind: 'world_setting', label: 'climate', section: 'climate' },
      { kind: 'world_setting', label: 'survival: thirst', section: 'survival', path: 'thirst' },
    ],
  })
  assert.deepEqual(sections.map((section) => section.key), ['changes', 'removes'])
  assert.deepEqual(sections[0].lines, [
    'morte · respawn.local: Cais → Templo', 'morte · respawn.novo: vazio → {"fundo":3}',
    'narrador · texto: Seco. → Seco. Sem piadas.', 'nova · texto: vazio → sim'])
  assert.deepEqual(sections[1].lines, ['Ajuste do mundo: clima', 'Ajuste do mundo: sobrevivência: thirst'])
})
