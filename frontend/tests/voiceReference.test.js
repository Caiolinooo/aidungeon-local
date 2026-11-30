import assert from 'node:assert/strict'
import test from 'node:test'
import { encodeWav, pickCut, REFERENCE_MAX_S } from '../src/voiceReference.js'

const RATE = 1000

function speech(seconds, pauses = []) {
  const out = new Float32Array(Math.round(seconds * RATE))
  for (let i = 0; i < out.length; i++) out[i] = 0.5 * Math.sin(i / 3)
  for (const [from, to] of pauses) out.fill(0, Math.round(from * RATE), Math.round(to * RATE))
  return out
}

test('referência curta fica inteira', () => {
  assert.equal(pickCut(speech(REFERENCE_MAX_S - 1), RATE), null)
})

test('referência longa é cortada na pausa antes do limite', () => {
  const cut = pickCut(speech(30, [[9.2, 9.6], [20, 21]]), RATE)
  assert.ok(cut / RATE > 9.2 && cut / RATE < 9.6, `corte em ${cut / RATE}s`)
})

test('sem pausa, corta no limite e nunca depois dele', () => {
  const cut = pickCut(speech(30), RATE)
  assert.ok(cut / RATE <= REFERENCE_MAX_S && cut / RATE >= 7, `corte em ${cut / RATE}s`)
})

test('encodeWav grava PCM16 mono com o cabeçalho certo', () => {
  const buf = encodeWav(new Float32Array([0, 1, -1]), 24000)
  const view = new DataView(buf)
  assert.equal(buf.byteLength, 44 + 6)
  assert.equal(String.fromCharCode(...new Uint8Array(buf, 0, 4)), 'RIFF')
  assert.equal(view.getUint32(24, true), 24000)
  assert.equal(view.getUint16(22, true), 1)
  assert.equal(view.getInt16(46, true), 32767)
  assert.equal(view.getInt16(48, true), -32768)
})
