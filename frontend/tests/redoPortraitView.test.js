import test from 'node:test'
import assert from 'node:assert/strict'

import { redoButton, redoWatchKey } from '../src/components/redoView.js'
import { heroFacts, heroForCharacter, heroHasProgress } from '../src/components/heroView.js'
import {
  PORTRAIT_MAX_BYTES, portraitFileError, portraitOrigin, previousPortraits,
} from '../src/components/portraitView.js'

test('refazer só aparece com turno desfeito guardado', () => {
  assert.deepEqual(redoButton(null), { show: false, disabled: true, title: '' })
  assert.deepEqual(redoButton({ available: false, allowed: true }), { show: false, disabled: true, title: '' })
  assert.deepEqual(redoButton({ available: true, allowed: true }),
    { show: true, disabled: false, title: 'Refazer o turno desfeito' })
})

test('refazer fica travado para convidado e durante a geração', () => {
  const guest = redoButton({ available: true, allowed: false })
  assert.equal(guest.show, true)
  assert.equal(guest.disabled, true)
  assert.match(guest.title, /anfitrião/)
  assert.equal(redoButton({ available: true, allowed: true }, { generating: true }).disabled, true)
  assert.equal(redoButton({ available: true, allowed: true }, { busy: true }).disabled, true)
})

test('a consulta ao backend refaz quando a história anda', () => {
  assert.equal(redoWatchKey([]), '0:')
  assert.equal(redoWatchKey(null), '0:')
  assert.equal(redoWatchKey([{ id: 4 }, { id: 9 }]), '2:9')
  assert.notEqual(redoWatchKey([{ id: 4 }]), redoWatchKey([{ id: 4 }, { id: 9 }]))
})

test('retrato enviado: tipo e tamanho conferidos antes do envio', () => {
  assert.equal(portraitFileError({ type: 'image/png', size: 2000 }), '')
  assert.equal(portraitFileError({ type: 'IMAGE/JPEG', size: 2000 }), '')
  assert.match(portraitFileError({ type: 'image/gif', size: 2000 }), /JPEG, PNG ou WebP/)
  assert.match(portraitFileError({ type: 'image/webp', size: PORTRAIT_MAX_BYTES + 1 }), /8 MB/)
  assert.match(portraitFileError({ type: 'image/png', size: 0 }), /vazio/)
  assert.match(portraitFileError(null), /Escolha/)
})

test('retratos anteriores: sem o atual e sem repetir', () => {
  const view = {
    current: { id: 'c', own: true },
    history: [{ id: 'b', own: false }, { id: 'c' }, { id: 'b' }, { id: 'a', own: true }, null],
  }
  assert.deepEqual(previousPortraits(view).map((p) => p.id), ['b', 'a'])
  assert.deepEqual(previousPortraits(null), [])
  assert.equal(portraitOrigin(view.current), 'Enviado por você')
  assert.equal(portraitOrigin(view.history[0]), 'Gerado pelo jogo')
  assert.equal(portraitOrigin(null), '')
})

test('herói salvo: classe e o que ele guarda', () => {
  assert.equal(heroFacts({ class: 'Guerreira', level: 3, items: [{ name: 'Remo' }, { name: 'Corda' }] }), 'Guerreira · guarda nível 3 e 2 itens')
  assert.equal(heroFacts({ class: '', level: 1, items: [{ name: 'Remo' }] }), 'guarda 1 item')
  assert.equal(heroFacts({ class: 'Barqueiro', level: 1, items: [] }), 'Barqueiro')
  assert.equal(heroFacts(null), '')
  assert.equal(heroHasProgress({ level: 1, items: [] }), false)
  assert.equal(heroHasProgress({ level: 2 }), true)
  assert.equal(heroHasProgress({ level: 1, items: [{ name: 'x' }] }), true)
})

test('salvar de novo o mesmo personagem atualiza o herói que já existe', () => {
  const heroes = [{ id: 'h1', name: 'Iara do Cais' }, { id: 'h2', name: 'Rui' }]
  assert.equal(heroForCharacter(heroes, '  iara do cais ')?.id, 'h1')
  assert.equal(heroForCharacter(heroes, 'Outra'), null)
  assert.equal(heroForCharacter(heroes, ''), null)
  assert.equal(heroForCharacter(null, 'Rui'), null)
})
