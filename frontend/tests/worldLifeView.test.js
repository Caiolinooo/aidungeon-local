import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import {
  RELATION_LEAD,
  npcEvents,
  relationWord,
  relationWords,
  unseenNewsKey,
} from '../src/components/drawer/worldLifeView.js'

// --- relação em palavras ---

test('relação morna (padrões da ficha) não vira palavra', () => {
  assert.equal(relationWord({}), '')
  assert.equal(relationWord({ trust: 40, fear: 10, affinity: 30 }), '')
  assert.equal(relationWord(null), '')
})

test('cortes de cada palavra', () => {
  assert.equal(relationWord({ affinity: 75 }), 'ama')
  assert.equal(relationWord({ affinity: 74 }), '')
  assert.equal(relationWord({ trust: 65 }), 'confia')
  assert.equal(relationWord({ trust: 64 }), '')
  assert.equal(relationWord({ fear: 60 }), 'teme')
  assert.equal(relationWord({ fear: 59 }), '')
  assert.equal(relationWord({ affinity: 10 }), 'odeia')
  assert.equal(relationWord({ affinity: 25, trust: 35 }), 'rival')
  assert.equal(relationWord({ affinity: 25, trust: 36 }), '')
  assert.equal(relationWord({ affinity: 26, trust: 20 }), '')
})

test('precedência: medo vence, depois ódio, amor, rivalidade e confiança', () => {
  assert.equal(relationWord({ fear: 80, affinity: 90 }), 'teme')
  assert.equal(relationWord({ fear: 80, affinity: 5 }), 'teme')
  assert.equal(relationWord({ affinity: 5, trust: 10 }), 'odeia')
  assert.equal(relationWord({ affinity: 90, trust: 90 }), 'ama')
  assert.equal(relationWord({ affinity: 20, trust: 30 }), 'rival')
  assert.equal(relationWord({ affinity: 60, trust: 80 }), 'confia')
})

test('números em texto também valem; lixo cai no padrão', () => {
  assert.equal(relationWord({ affinity: '80' }), 'ama')
  assert.equal(relationWord({ affinity: 'muito', trust: 70 }), 'confia')
})

test('cada palavra tem como entrar na frase', () => {
  assert.deepEqual(Object.keys(RELATION_LEAD).sort(), ['ama', 'confia', 'odeia', 'rival', 'teme'])
  assert.equal(RELATION_LEAD.confia, 'confia em')
  assert.equal(RELATION_LEAD.rival, 'rival de')
})

test('até 3 relações, as fortes primeiro, só de NPCs conhecidos', () => {
  const sheet = {
    relations: {
      c1: { trust: 70, fear: 10, affinity: 40 },
      c2: { trust: 40, fear: 10, affinity: 30 },
      c3: { trust: 50, fear: 10, affinity: 90, history: ['salvou ela no incêndio'] },
      c4: { trust: 20, fear: 10, affinity: 5, reason: 'roubou o barco' },
      c5: { trust: 40, fear: 75, affinity: 30 },
      gone: { trust: 90, fear: 0, affinity: 95 },
      bad: 'x',
    },
  }
  const names = { c1: 'Rui', c2: 'Bia', c3: 'Nara', c4: 'Tomás', c5: 'Velho Jó' }
  const got = relationWords(sheet, names)
  assert.deepEqual(got.map((row) => [row.id, row.word]), [['c4', 'odeia'], ['c3', 'ama'], ['c5', 'teme']])
  assert.equal(got[0].text, 'odeia Tomás')
  assert.equal(got[0].reason, 'roubou o barco')
  assert.equal(got[1].reason, 'salvou ela no incêndio')
  assert.equal(got[1].name, 'Nara')
  assert.deepEqual(relationWords(sheet, names, 5).map((row) => row.word), ['odeia', 'ama', 'teme', 'confia'])
  assert.equal(relationWords(sheet, names, 5)[3].text, 'confia em Rui')
  assert.deepEqual(relationWords({}, names), [])
  assert.deepEqual(relationWords(null, names), [])
})

test('mesma palavra: a mais intensa primeiro', () => {
  const sheet = { relations: { a: { affinity: 80 }, b: { affinity: 95 } } }
  assert.deepEqual(relationWords(sheet, { a: 'A', b: 'B' }).map((row) => row.id), ['b', 'a'])
})

// --- acontecimentos do NPC ---

test('últimos 3 acontecimentos do NPC, sem vazios', () => {
  assert.deepEqual(npcEvents({ events: ['a', ' ', 'b', 'c', 'd'] }), ['a', 'b', 'c'])
  assert.deepEqual(npcEvents({ events: [{ text: 'x' }, 'y'] }), ['x', 'y'])
  assert.deepEqual(npcEvents({}), [])
  assert.deepEqual(npcEvents(null), [])
})

// --- notícias vistas ---

test('chave das notícias novas: vazia sem novidade', () => {
  assert.equal(unseenNewsKey([{ id: 'e1', new: true }, { id: 'e2', new: false }, { id: 'e3', new: true }]), 'e1|e3')
  assert.equal(unseenNewsKey([{ id: 'e1', new: false }]), '')
  assert.equal(unseenNewsKey(null), '')
})

// --- ligação nas telas ---

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('api tem simNewsSeen na rota do contrato', () => {
  const api = read('../src/api.js')
  assert.match(api, /simNewsSeen: \(id\) =>\s*request\(`\/adventures\/\$\{id\}\/sim\/news\/seen`, \{ method: 'POST'/)
})

test('central de jobs nomeia os jobs da vida do mundo', () => {
  const jobs = read('../src/components/AdventureJobs.jsx')
  assert.match(jobs, /npc_profile: 'Perfil dos personagens'/)
  assert.match(jobs, /world_chronicle: 'Crônica do dia'/)
})

test('Diário marca as notícias como vistas e a aba NPCs usa palavras', () => {
  const sim = read('../src/components/drawer/SimTab.jsx')
  assert.match(sim, /api\.simNewsSeen\(id\)/)
  assert.match(sim, /unseenNewsKey\(/)
  const npcs = read('../src/components/drawer/NpcsTab.jsx')
  assert.match(npcs, /relationWords\(/)
  assert.match(npcs, /npcEvents\(/)
  assert.doesNotMatch(npcs, /afin\. \{relation\.affinity/)
})
