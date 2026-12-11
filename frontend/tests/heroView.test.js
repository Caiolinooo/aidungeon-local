import test from 'node:test'
import assert from 'node:assert/strict'
import {
  NEW_CHARACTER, carryHint, inviteLine, joinChoices, joinNotice,
  needsHeroChoice,
} from '../src/components/heroView.js'

const iara = { id: 'h1', name: 'Iara', class: 'Barqueira', level: 3, items: [{ name: 'Remo', qty: 1 }], voice: 'F1' }
const rui = { id: 'h2', name: 'Rui', class: '', level: 1, items: [], voice: '' }
const open = { heroes_allowed: true, needs_character: true, full: false }

// ------------------------------------------------ entrar numa mesa com herói
test('join choices start with a new character and then list the saved heroes', () => {
  const choices = joinChoices([iara, rui, null, { name: 'sem id' }])
  assert.deepEqual(choices.map((choice) => choice.id), ['', 'h1', 'h2'])
  assert.equal(choices[0], NEW_CHARACTER)
  assert.equal(choices[0].name, 'Novo personagem')
  assert.equal(choices[1].hint, 'Barqueira · guarda nível 3 e 1 item')
  assert.equal(choices[2].hint, 'Herói salvo')
  assert.equal(choices[1].hero, iara)
  assert.deepEqual(joinChoices(null).map((choice) => choice.id), [''])
})

test('the choice is asked only when a saved hero can actually enter the table', () => {
  assert.equal(needsHeroChoice(open, [iara]), true)
  assert.equal(needsHeroChoice(open, []), false)                                   // sem heróis salvos
  assert.equal(needsHeroChoice({ ...open, heroes_allowed: false }, [iara]), false) // mundo só de prontos
  assert.equal(needsHeroChoice({ ...open, needs_character: false }, [iara]), false) // já tem personagem lá
  assert.equal(needsHeroChoice({ ...open, full: true }, [iara]), false)            // mesa cheia
  assert.equal(needsHeroChoice(null, [iara]), false)
})

test('invite line names the host and the seats', () => {
  assert.equal(inviteLine({ owner: 'Ana', players: 2, max_seats: 5 }), 'Mesa de Ana · 2 de 5 lugares')
  assert.equal(inviteLine({ owner: '', players: 1, max_seats: 4 }), 'Mesa · 1 de 4 lugares')
  assert.equal(inviteLine({ owner: 'Ana' }), 'Mesa de Ana')
  assert.equal(inviteLine(), 'Mesa')
})

test('carry hint follows the host rule and stays quiet for a hero with nothing to carry', () => {
  assert.equal(carryHint(iara, true), 'O anfitrião desta mesa deixa trazer nível e itens.')
  assert.equal(carryHint(iara, false), 'Nesta mesa o herói começa no nível 1, sem os itens guardados.')
  assert.equal(carryHint(iara), 'Nível e itens só entram se o anfitrião da mesa permitir.')
  assert.equal(carryHint(rui, true), '')
  assert.equal(carryHint(null, true), '')
})

test('join notice tells who entered, what came along, and when the hero was not used', () => {
  assert.equal(joinNotice({ adventure_id: 'a' }), '')
  assert.equal(joinNotice(null), '')
  assert.equal(joinNotice({ hero: { applied: true, name: 'Iara', carried: false } }), 'Você entrou como Iara.')
  assert.equal(joinNotice({ hero: { applied: true, name: 'Iara', carried: true } }),
    'Você entrou como Iara. Nível e itens vieram junto.')
  assert.equal(joinNotice({ hero: { applied: false, message: 'Você já tem personagem nesta mesa; o herói não foi usado.' } }),
    'Você já tem personagem nesta mesa; o herói não foi usado.')
  assert.equal(joinNotice({ hero: { applied: false } }), 'O herói não foi usado nesta mesa.')
})
