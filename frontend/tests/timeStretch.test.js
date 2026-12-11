import assert from 'node:assert/strict'
import test from 'node:test'
import { clampSpeed, createTimeStretcher, stretchPcm16 } from '../src/timeStretch.js'

const RATE = 24000

function tone(hz, seconds, amp = 12000) {
  const out = new Int16Array(Math.round(RATE * seconds))
  for (let i = 0; i < out.length; i += 1) out[i] = Math.round(Math.sin((2 * Math.PI * hz * i) / RATE) * amp)
  return out
}

// Frequência pela contagem de cruzamentos por zero (subida), fora das bordas.
function pitchOf(samples) {
  const from = Math.floor(samples.length * 0.1)
  const to = Math.floor(samples.length * 0.9)
  let crossings = 0
  for (let i = from + 1; i < to; i += 1) if (samples[i - 1] < 0 && samples[i] >= 0) crossings += 1
  return (crossings * RATE) / (to - from)
}

function rms(samples) {
  const from = Math.floor(samples.length * 0.1)
  const to = Math.floor(samples.length * 0.9)
  let sum = 0
  for (let i = from; i < to; i += 1) sum += samples[i] * samples[i]
  return Math.sqrt(sum / (to - from))
}

test('velocidade 1 não toca no áudio', () => {
  const input = tone(220, 0.2)
  const stretcher = createTimeStretcher({ sampleRate: RATE, speed: 1 })
  assert.equal(stretcher.bypass, true)
  assert.equal(stretcher.process(input), input)
  assert.equal(stretcher.flush().length, 0)
})

test('mais rápido encurta a fala e mantém o tom', () => {
  const input = tone(220, 1)
  for (const speed of [1.25, 1.5, 2]) {
    const out = stretchPcm16(input, { sampleRate: RATE, speed })
    const expected = input.length / speed
    assert.ok(Math.abs(out.length - expected) / expected < 0.04, `duração a ${speed}x: ${out.length}`)
    // Com playbackRate puro o tom subiria para 220 * speed.
    assert.ok(Math.abs(pitchOf(out) - 220) < 220 * 0.03, `tom a ${speed}x: ${pitchOf(out)}`)
    assert.ok(Math.abs(rms(out) - rms(input)) / rms(input) < 0.15, `volume a ${speed}x`)
  }
})

test('mais devagar alonga a fala e mantém o tom', () => {
  const input = tone(180, 1)
  for (const speed of [0.5, 0.75]) {
    const out = stretchPcm16(input, { sampleRate: RATE, speed })
    const expected = input.length / speed
    assert.ok(Math.abs(out.length - expected) / expected < 0.04, `duração a ${speed}x: ${out.length}`)
    assert.ok(Math.abs(pitchOf(out) - 180) < 180 * 0.03, `tom a ${speed}x: ${pitchOf(out)}`)
    assert.ok(Math.abs(rms(out) - rms(input)) / rms(input) < 0.15, `volume a ${speed}x`)
  }
})

test('em fluxo, pedaços de qualquer tamanho dão o mesmo resultado', () => {
  const input = tone(200, 1.3)
  const whole = stretchPcm16(input, { sampleRate: RATE, speed: 1.5 })
  const stretcher = createTimeStretcher({ sampleRate: RATE, speed: 1.5 })
  const parts = []
  let at = 0
  for (const size of [1, 4096, 333, 9000, 17, 4096, 12000, 5000]) {
    if (at >= input.length) break
    parts.push(stretcher.process(input.subarray(at, at + size)))
    at += size
  }
  if (at < input.length) parts.push(stretcher.process(input.subarray(at)))
  parts.push(stretcher.flush())
  const joined = Int16Array.from(parts.flatMap((part) => Array.from(part)))
  assert.deepEqual(joined, whole)
  // Depois do fim não sai mais nada.
  assert.equal(stretcher.process(tone(200, 0.1)).length, 0)
  assert.equal(stretcher.flush().length, 0)
})

test('silêncio, fala curta e fim sem estalo', () => {
  assert.equal(stretchPcm16(new Int16Array(0), { speed: 1.5 }).length, 0)
  const tiny = tone(220, 0.01)
  assert.deepEqual(stretchPcm16(tiny, { sampleRate: RATE, speed: 1.5 }), tiny)
  const out = stretchPcm16(tone(220, 0.5), { sampleRate: RATE, speed: 1.5 })
  assert.ok(out.every((v) => Number.isFinite(v) && v >= -32768 && v <= 32767))
  // Nenhum salto maior que o do próprio seno entre amostras vizinhas.
  let jump = 0
  for (let i = 1; i < out.length; i += 1) jump = Math.max(jump, Math.abs(out[i] - out[i - 1]))
  assert.ok(jump < 2200, `salto de ${jump}`)
})

test('faixa de velocidade', () => {
  assert.equal(clampSpeed(3), 2)
  assert.equal(clampSpeed(0.1), 0.5)
  assert.equal(clampSpeed('1.25'), 1.25)
  assert.equal(clampSpeed('x'), 1)
  assert.equal(clampSpeed(undefined), 1)
})
