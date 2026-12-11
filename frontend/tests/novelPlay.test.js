import assert from 'node:assert/strict'
import test from 'node:test'
import {
  advanceAction, beatSpeech, beatTurnView, castTalkCard, loadAutoVoice, novelActBlocker,
  opensInScene, replyErrorText, saveAutoVoice, takeStartView,
} from '../src/components/novelPlay.js'
import { appendStreamResult, commandForKey, mapNovel } from '../src/api/visualNovel.js'
import { createLineVoice } from '../src/lineVoice.js'

function memoryStorage() {
  const data = new Map()
  globalThis.localStorage = {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key),
  }
  return data
}

const CARDS = [
  { id: 'c-hero', type: 'character', title: 'Tessa', player_username: 'ana', voice: 'clone-ana' },
  { id: 'c-mira', type: 'character', title: 'Mira', voice: 'clone-mira' },
  { id: 'c-dead', type: 'character', title: 'Orlo', sheet: { status: 'dead' } },
  { id: 'c-inn', type: 'location', title: 'Estalagem' },
]

function novel(actions) {
  return mapNovel({ adventure: { id: 'a1', title: 'Teste', actions }, cards: CARDS, jobs: [], events: [] })
}

test('na cena dá para agir, salvo o que depende da tela do jogo', () => {
  assert.equal(novelActBlocker({}), '')
  assert.match(novelActBlocker({ needsCharacter: true }), /personagem/)
  assert.match(novelActBlocker({ adventureOver: true }), /terminou/)
  assert.match(novelActBlocker({ coopActive: true }), /Rodada simultânea/)
  assert.match(novelActBlocker({ turnBlocked: true }), /sua vez/)
  assert.match(novelActBlocker({ generating: true }), /narrador/)
})

test('recusas do servidor viram frases curtas em português', () => {
  assert.equal(replyErrorText({ code: 'not_your_turn', message: 'x' }), 'Ainda não é a sua vez.')
  assert.match(replyErrorText({ code: 'coop_round' }), /rodada simultânea/)
  assert.equal(replyErrorText({ status: 0 }), 'Sem conexão com o servidor.')
  assert.equal(replyErrorText({ message: 'Texto longo demais' }), 'Texto longo demais')
  assert.equal(replyErrorText(null), 'Não foi possível enviar a resposta.')
})

test('Espaço e Enter avançam; no quadro atual da cena jogável levam à resposta', () => {
  assert.deepEqual(commandForKey(' ', { tag: 'DIV' }), { type: 'next' })
  assert.deepEqual(commandForKey('Enter', { tag: 'DIV' }), { type: 'next' })
  assert.equal(commandForKey('Enter', { tag: 'BUTTON' }), null)
  assert.equal(commandForKey('Enter', { tag: 'TEXTAREA' }), null)
  assert.equal(commandForKey('Enter', { tag: 'DIV', shiftKey: true }), null)
  assert.deepEqual(commandForKey('ArrowLeft', { tag: 'DIV' }), { type: 'prev' })
  assert.equal(advanceAction({ index: 1 }, 3, { playable: true }), 'next')
  assert.equal(advanceAction({ index: 2 }, 3, { playable: true }), 'reply')
  assert.equal(advanceAction({ index: 2 }, 3, { playable: false }), 'next')
  assert.equal(advanceAction({ index: 0 }, 0, { playable: true }), 'next')
})

test('o retrato de um NPC abre conversa; jogador, morto e lugar não', () => {
  const model = novel([
    { id: 1, seq: 1, type: 'continue', text: 'Mira encara Tessa. Orlo jaz no chão da Estalagem.' },
  ])
  const cast = model.beats[0].cast
  const mira = cast.find((person) => person.title === 'Mira')
  assert.equal(mira.cardId, 'c-mira')
  assert.equal(castTalkCard(mira, CARDS).id, 'c-mira')
  assert.equal(castTalkCard(cast.find((person) => person.title === 'Tessa'), CARDS), null)
  assert.equal(castTalkCard(cast.find((person) => person.title === 'Orlo'), CARDS), null)
  assert.equal(castTalkCard({ title: 'Ninguém' }, CARDS), null)
  // Sem id no elenco (dado antigo), vale o nome.
  assert.equal(castTalkCard({ title: 'mira' }, CARDS).id, 'c-mira')
})

test('a fala do jogador usa a voz do card dele; a narração pede o plano de vozes', () => {
  const model = novel([
    { id: 1, seq: 1, type: 'say', text: 'Quem é você?', actor: 'Tessa' },
    { id: 2, seq: 2, type: 'continue', text: 'Mira sorri. "Uma amiga."' },
    { id: 3, seq: 3, type: 'see', text: '' },
  ])
  const said = beatSpeech(model.beats[0], CARDS)
  assert.equal(said.voice, 'clone-ana')
  assert.equal(said.plan, false)
  assert.match(said.text, /Quem é você/)
  // A fala sai na velocidade da voz do mundo da ficha (1 sem ela).
  assert.equal(said.speed, 1)
  const slow = CARDS.map((card) => (card.voice === 'clone-ana' ? { ...card, voice_speed: 0.8 } : card))
  assert.equal(beatSpeech(model.beats[0], slow).speed, 0.8)
  assert.deepEqual(beatSpeech(model.beats[1], CARDS), { text: 'Mira sorri. "Uma amiga."', voice: null, plan: true })
  assert.equal(beatSpeech(model.beats[2], CARDS), null)
})

test('o turno narrado entra como quadros novos, com os chips do resultado', () => {
  const before = novel([{ id: 1, seq: 1, type: 'start', text: 'A estrada segue.' }])
  const after = appendStreamResult(before, {
    player_action: {
      id: 2, seq: 2, type: 'do', text: 'Abro o baú', actor: 'Tessa',
      rules: { turn: 4, outcome: { tier: 'success' }, effects: [{ kind: 'gold', label: '+12 ouro', tone: 'good' }] },
    },
    action: { id: 3, seq: 3, type: 'continue', text: 'A tampa cede.' },
  })
  assert.equal(after.beats.length, 3)
  const view = beatTurnView(after.beats[1])
  assert.equal(view.turn, 4)
  assert.equal(view.effects.length, 1)
  assert.equal(view.effects[0].label, '+12 ouro')
  // Narração e quadros sem resultado não ganham cartão.
  assert.equal(beatTurnView(after.beats[2]), null)
  assert.equal(beatTurnView(before.beats[0]), null)
  // Chip ao vivo vale enquanto o gravado não chega.
  const bare = { type: 'do', actionId: 9, rules: null }
  assert.equal(beatTurnView(bare), null)
  assert.equal(beatTurnView(bare, { 9: { effects: [{ kind: 'xp', label: '+5 XP' }] } }).effects.length, 1)
})

test('voz automática: vale a escolha da cena; sem escolha, a preferência da aventura', () => {
  memoryStorage()
  assert.equal(loadAutoVoice(false), false)
  assert.equal(loadAutoVoice(true), true)
  saveAutoVoice(false)
  assert.equal(loadAutoVoice(true), false)
  saveAutoVoice(true)
  assert.equal(loadAutoVoice(false), true)
})

test('mundo com start_view cena abre a aventura nova na cena, uma vez', () => {
  memoryStorage()
  const fresh = { id: 'adv-1', sim_state: { world: { start_view: 'cena' } }, actions: [{ type: 'start', text: 'Começo.' }] }
  assert.equal(opensInScene(fresh), true)
  assert.equal(opensInScene({ ...fresh, sim_state: JSON.stringify(fresh.sim_state) }), true)
  assert.equal(opensInScene({ ...fresh, sim_state: { world: { start_view: 'historia' } } }), false)
  assert.equal(opensInScene({ ...fresh, sim_state: {} }), false)
  // Convidado não recebe o mundo: a visão vem solta no estado público.
  assert.equal(opensInScene({ ...fresh, sim_state: { start_view: 'cena' } }), true)
  // Já jogada: abre onde o jogador estava, não na cena.
  assert.equal(opensInScene(fresh, [{ type: 'start' }, { type: 'do', text: 'Ando' }]), false)
  assert.equal(takeStartView(fresh, fresh.actions), true)
  assert.equal(takeStartView(fresh, fresh.actions), false)
  assert.equal(takeStartView({ ...fresh, id: '' }, fresh.actions), false)
})

test('com plano, a narração sai em trechos com a voz de cada NPC', async () => {
  globalThis.window = { addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }
  const asked = []
  const voice = createLineVoice({
    adventureId: 'a1',
    deps: {
      plan: async () => ({ segments: [
        { text: 'Mira sorri.', voice: null, emotion: null },
        { text: 'Uma amiga.', voice: 'clone-mira', emotion: 'calm' },
      ] }),
      ttsStream: async (part) => { asked.push([part.text, part.voice, part.emotion]); return {} },
      readAhead: (res) => res,
      readWav: async (response, { onFormat, onSamples }) => { onFormat({ sampleRate: 24000 }); onSamples(new ArrayBuffer(4)) },
      createPlayer: ({ onEnded }) => ({ start() {}, write() {}, finish() { setTimeout(onEnded, 0) }, stop() {} }),
    },
  })
  assert.equal(await voice.speak('Mira sorri. "Uma amiga."', { plan: true }), true)
  assert.deepEqual(asked.map(([text, who]) => [text, who]), [['Mira sorri.', null], ['Uma amiga.', 'clone-mira']])
  assert.equal(asked[1][2], 'calm')
})

test('sem plano disponível, a linha inteira sai na voz dada', async () => {
  globalThis.window = { addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }
  const asked = []
  const voice = createLineVoice({
    deps: {
      plan: async () => { throw new Error('fora do ar') },
      ttsStream: async (part) => { asked.push([part.text, part.voice]); return {} },
      readAhead: (res) => res,
      readWav: async (response, { onFormat, onSamples }) => { onFormat({ sampleRate: 24000 }); onSamples(new ArrayBuffer(4)) },
      createPlayer: ({ onEnded }) => ({ start() {}, write() {}, finish() { setTimeout(onEnded, 0) }, stop() {} }),
    },
  })
  assert.equal(await voice.speak('A porta range.', { plan: true, voice: 'v9' }), true)
  assert.deepEqual(asked, [['A porta range.', 'v9']])
})
