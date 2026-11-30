import assert from 'node:assert/strict'
import test from 'node:test'
import { rms, silenceReached, SILENCE_STOP_MS } from '../src/liveDictation.js'

test('silêncio antes de falar não encerra a gravação', () => {
  assert.equal(silenceReached({ heardSpeech: false, lastLoudAt: 0, now: 60000 }), false)
})

test('pausa depois da fala encerra só depois do limite', () => {
  assert.equal(silenceReached({ heardSpeech: true, lastLoudAt: 1000, now: 1000 + SILENCE_STOP_MS - 1 }), false)
  assert.equal(silenceReached({ heardSpeech: true, lastLoudAt: 1000, now: 1000 + SILENCE_STOP_MS }), true)
})

test('rms mede o volume', () => {
  assert.equal(rms(new Float32Array(4)), 0)
  assert.ok(Math.abs(rms(Float32Array.from([0.5, -0.5, 0.5, -0.5])) - 0.5) < 1e-9)
})
