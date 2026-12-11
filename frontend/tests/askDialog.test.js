import test from 'node:test'
import assert from 'node:assert/strict'

import { confirmDialog, currentAsk, dismissAsk, promptDialog, settleAsk, subscribeAsk } from '../src/components/askDialog.js'

test('sem host montado, cai no diálogo nativo com o mesmo resultado', async () => {
  const before = globalThis.window
  const seen = []
  globalThis.window = {
    confirm: (message) => { seen.push(['confirm', message]); return true },
    prompt: (message, initial) => { seen.push(['prompt', message, initial]); return 'Relíquias' },
  }
  try {
    assert.equal(await confirmDialog('Apagar esta mensagem para toda a mesa?'), true)
    assert.equal(await promptDialog('Novo nome da coleção', 'Retratos'), 'Relíquias')
    assert.deepEqual(seen, [
      ['confirm', 'Apagar esta mensagem para toda a mesa?'],
      ['prompt', 'Novo nome da coleção', 'Retratos'],
    ])
  } finally {
    globalThis.window = before
  }
})

test('sem host e sem navegador, a confirmação é negada e a pergunta cancela', async () => {
  const before = globalThis.window
  globalThis.window = undefined
  try {
    assert.equal(await confirmDialog('Apagar?'), false)
    assert.equal(await promptDialog('Nome', 'x'), null)
  } finally {
    globalThis.window = before
  }
})

test('com host: uma pergunta por vez, na ordem, e cada resposta vai para quem perguntou', async () => {
  let changes = 0
  const off = subscribeAsk(() => { changes += 1 })
  try {
    const first = confirmDialog('Apagar esta mensagem para toda a mesa?', { danger: true, confirmLabel: 'Apagar' })
    const second = promptDialog('Recado para Bia (por que a ação voltou):', '')
    const third = promptDialog('Novo nome da coleção', 'Retratos')

    const a = currentAsk()
    assert.equal(a.kind, 'confirm')
    assert.equal(a.message, 'Apagar esta mensagem para toda a mesa?')
    assert.equal(a.danger, true)
    assert.equal(a.confirmLabel, 'Apagar')

    settleAsk(a.id, true)
    settleAsk(a.id, false) // resposta repetida não vale
    assert.equal(await first, true)

    const b = currentAsk()
    assert.equal(b.kind, 'prompt')
    assert.equal(b.initial, '')
    settleAsk(b.id, '') // OK com o campo vazio devolve texto vazio, como o prompt nativo
    assert.equal(await second, '')

    const c = currentAsk()
    assert.equal(c.initial, 'Retratos')
    dismissAsk(c.id) // fechar = cancelar
    assert.equal(await third, null)

    assert.equal(currentAsk(), null)
    assert.ok(changes >= 5)
  } finally {
    off()
  }
})

test('fechar uma confirmação vale como não', async () => {
  const off = subscribeAsk(() => {})
  try {
    const answer = confirmDialog('Sair da mesa?')
    dismissAsk(currentAsk().id)
    assert.equal(await answer, false)
  } finally {
    off()
  }
})
