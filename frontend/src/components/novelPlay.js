// Regras puras da cena cinematográfica como tela de jogo (Play → Cena):
// quando dá para agir ali, o que Espaço/Enter fazem, que voz fala o quadro,
// com quem o retrato abre conversa e se a história já começa na cena.
// Sem React, para os testes do node --test.

import { castCardAction } from './sceneTalk.js'
import { mergeTurnRules, presentTurn } from './turnResultView.js'

// Motivo para não agir de dentro da cena; '' quando dá. Os fluxos que só
// existem na tela do jogo (criar personagem, rodada simultânea) voltam a ela.
export function novelActBlocker({ needsCharacter, adventureOver, coopActive, turnBlocked, generating } = {}) {
  if (needsCharacter) return 'Crie seu personagem no jogo antes de agir.'
  if (adventureOver) return 'A história terminou. Você ainda pode rever as cenas.'
  if (coopActive) return 'Rodada simultânea aberta: envie sua intenção pela tela do jogo.'
  if (turnBlocked) return 'Espere a sua vez para agir.'
  if (generating) return 'O narrador está escrevendo. Espere a narração terminar.'
  return ''
}

const REPLY_ERRORS = {
  not_your_turn: 'Ainda não é a sua vez.',
  coop_round: 'Há uma rodada simultânea aberta. Envie sua intenção pela tela do jogo.',
  character_required: 'Crie seu personagem no jogo antes de agir.',
  adventure_ended: 'A história terminou.',
  generation_active: 'O narrador ainda está escrevendo. Tente de novo em instantes.',
  stream_incomplete: 'A narração não chegou. Tente de novo.',
  stream_interrupted: 'A narração foi interrompida. Confira o jogo antes de reenviar.',
}

export function replyErrorText(error) {
  const known = REPLY_ERRORS[String(error?.code || '')]
  if (known) return known
  if (error?.status === 0) return 'Sem conexão com o servidor.'
  return String(error?.message || 'Não foi possível enviar a resposta.')
}

// Espaço/Enter no quadro: avança; no quadro atual de uma cena jogável, leva
// ao campo de resposta em vez de sair para o "fim do registro".
export function advanceAction(cursor, count, { playable = false } = {}) {
  const total = Math.max(0, Number(count) || 0)
  const index = Number(cursor?.index) || 0
  if (playable && total > 0 && index === total - 1) return 'reply'
  return 'next'
}

function cardFor(person, cards) {
  const list = Array.isArray(cards) ? cards : []
  const id = String(person?.cardId || '')
  if (id) {
    const byId = list.find((card) => String(card?.id || '') === id)
    if (byId) return byId
  }
  const title = String(person?.title || '').trim().toLowerCase()
  if (!title) return null
  return list.find((card) => String(card?.title || '').trim().toLowerCase() === title) || null
}

// Card com quem o retrato abre conversa; null para o próprio jogador, outros
// jogadores, lugares e quem não pode falar (morto, sumido).
export function castTalkCard(person, cards) {
  const card = cardFor(person, cards)
  return card && castCardAction(card) === 'talk' ? card : null
}

const PLAYER_TYPES = new Set(['do', 'say', 'story'])

// O que falar deste quadro. A fala do jogador sai na voz do card dele; a
// narração pede o plano de vozes (narrador + falas de NPC com voz no card).
export function beatSpeech(beat, cards) {
  const text = String(beat?.text || '').trim()
  if (!text) return null
  if (PLAYER_TYPES.has(beat?.type)) {
    const speaker = (beat.cast || []).find((person) => person?.speaking)
    const card = speaker ? cardFor(speaker, cards) : null
    // voice_speed: velocidade da voz do mundo desta ficha (vem com a lista de fichas).
    return { text, voice: String(card?.voice || '') || null, plan: false, speed: Number(card?.voice_speed) || 1 }
  }
  return { text, voice: null, plan: true }
}

// Chips do turno no quadro da ação do jogador (mesmo cartão do feed).
export function beatTurnView(beat, liveChips) {
  if (!beat || !PLAYER_TYPES.has(beat.type)) return null
  const live = beat.actionId != null && liveChips ? liveChips[String(beat.actionId)] : null
  return presentTurn(mergeTurnRules(live, beat.rules))
}

const AUTO_VOICE_KEY = 'aidl:novel-auto-voice'

function storage() {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

// Voz automática da cena: a escolha feita aqui vale; sem escolha, segue a
// preferência "narrar automaticamente" da aventura.
export function loadAutoVoice(fallback = false) {
  let saved = null
  try { saved = storage()?.getItem(AUTO_VOICE_KEY) ?? null } catch { saved = null }
  if (saved === '1') return true
  if (saved === '0') return false
  return !!fallback
}

export function saveAutoVoice(on) {
  try { storage()?.setItem(AUTO_VOICE_KEY, on ? '1' : '0') } catch { /* sem armazenamento */ }
  return !!on
}

// Mundo com `start_view: 'cena'`: a aventura recém-criada abre na cena. Só
// antes da primeira ação do jogador, e uma vez por aventura neste aparelho.
export function opensInScene(adventure, actions) {
  let sim = adventure?.sim_state
  if (typeof sim === 'string') {
    try { sim = JSON.parse(sim) } catch { sim = null }
  }
  if (!sim || typeof sim !== 'object') return false
  // O dono recebe o mundo inteiro; o convidado, só `start_view` (o texto do mundo é do dono).
  const view = sim.world && typeof sim.world === 'object' ? sim.world.start_view : sim.start_view
  if (view !== 'cena') return false
  const list = Array.isArray(actions) ? actions : (Array.isArray(adventure?.actions) ? adventure.actions : [])
  return !list.some((action) => PLAYER_TYPES.has(String(action?.type || '')))
}

const START_SEEN_KEY = 'aidl:start-view-seen:'

export function takeStartView(adventure, actions) {
  const id = String(adventure?.id || '')
  if (!id || !opensInScene(adventure, actions)) return false
  const store = storage()
  try {
    if (store?.getItem(START_SEEN_KEY + id)) return false
    store?.setItem(START_SEEN_KEY + id, '1')
  } catch { /* sem armazenamento: abre mesmo assim */ }
  return true
}
