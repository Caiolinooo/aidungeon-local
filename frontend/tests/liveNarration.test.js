import assert from 'node:assert/strict'
import test from 'node:test'
import { FIRST_PIECE_MIN, PIECE_MIN, takeReady } from '../src/liveNarration.js'

function pieces(text, final = true) {
  const out = []
  let cursor = 0
  for (;;) {
    const ready = takeReady(text, cursor, out.length ? PIECE_MIN : FIRST_PIECE_MIN)
    if (!ready) break
    out.push(ready.piece)
    cursor = ready.next
  }
  const rest = text.slice(cursor).trim()
  if (final && rest) out.push(rest)
  return out
}

test('frase incompleta ainda não sai', () => {
  assert.equal(takeReady('A porta range devagar enquanto você entra na sala escura', 0, FIRST_PIECE_MIN), null)
})

test('o primeiro pedaço sai na primeira frase longa o bastante', () => {
  const text = 'A porta range devagar enquanto você entra na sala escura. O vento '
  const ready = takeReady(text, 0, FIRST_PIECE_MIN)
  assert.equal(ready.piece, 'A porta range devagar enquanto você entra na sala escura.')
})

test('a última frase só sai quando vem o espaço depois do ponto', () => {
  assert.equal(takeReady('Você entra na sala escura e sente o cheiro de mofo.', 0, FIRST_PIECE_MIN), null)
})

test('não corta com aspas abertas nem logo depois delas', () => {
  const text = 'Marina se vira para você e sorri de leve. "Você veio mesmo. Achei que não viria." Ela guarda a faca. '
  const out = pieces(text)
  assert.ok(out.every((p) => (p.split('"').length - 1) % 2 === 0), JSON.stringify(out))
  assert.equal(out.join(' ').replace(/\s+/g, ' '), text.trim())
})

test('o primeiro pedaço pode parar na vírgula de uma frase longa', () => {
  const text = 'A luz laranja do fim de tarde atravessa as janelas do estúdio, desenhando sombras compridas no chão '
  const ready = takeReady(text, 0, FIRST_PIECE_MIN, { clause: true })
  assert.equal(ready.piece, 'A luz laranja do fim de tarde atravessa as janelas do estúdio,')
  assert.equal(takeReady(text, 0, FIRST_PIECE_MIN), null)
})

test('nenhuma palavra se perde entre os pedaços', () => {
  const text = 'O sol se põe. A luz laranja atravessa as janelas de vidro do estúdio e desenha sombras longas no chão de concreto. '
    + 'Você ouve o zumbido dos servidores! Ninguém responde ao seu chamado… O monitor pisca.\n\nLá fora a cidade acende'
  assert.equal(pieces(text).join(' ').replace(/\s+/g, ' '), text.replace(/\s+/g, ' ').trim())
})
