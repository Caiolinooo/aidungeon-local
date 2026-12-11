import assert from 'node:assert/strict'
import test from 'node:test'
import {
  createSpeechOnce, lineLabel, lineVoiceFromPlan, spokenLines,
} from '../src/components/streamSpeech.js'
import { createLineVoice } from '../src/lineVoice.js'

const texts = (rows) => rows.map((row) => row.text)

test('a fala aparece quando fecha no stream, sem esperar o fim do turno', () => {
  const full = 'A porta range. "Quem vem lá?", pergunta Marina. O vento responde.\n"Sou eu", diz Tomé, baixando o capuz.'
  // Aspas ainda abertas: nada.
  assert.deepEqual(spokenLines('A porta range. "Quem vem'), [])
  // Fechou, mas quem falou vem depois: espera a frase acabar.
  assert.deepEqual(spokenLines('A porta range. "Quem vem lá?", pergunta'), [])
  const first = spokenLines('A porta range. "Quem vem lá?", pergunta Marina. O ven')
  assert.deepEqual(texts(first), ['Quem vem lá?'])
  assert.equal(first[0].context, 'A porta range. "Quem vem lá?", pergunta Marina.')
  assert.equal(first[0].label, '“Quem vem lá?”')
  // O resto do turno chega: a primeira fala não muda, a segunda entra.
  const end = spokenLines(full, { done: true })
  assert.deepEqual(texts(end), ['Quem vem lá?', 'Sou eu'])
  assert.deepEqual(end[0], first[0])
  assert.equal(end[1].context, '"Sou eu", diz Tomé, baixando o capuz.')
})

test('cada pedaço novo do stream só acrescenta falas no fim', () => {
  const full = 'Ela ri. “Você demorou.” Tomé dá de ombros. “A estrada estava fechada”, diz ele.\n'
    + '— Entra logo — resmunga Marina. — Está frio.\nNinguém responde. «Fechem a porta», grita o velho lá do fundo.'
  let seen = []
  for (let size = 1; size <= full.length; size += 1) {
    const now = spokenLines(full.slice(0, size))
    assert.deepEqual(now.slice(0, seen.length), seen, `mudou em ${size}`)
    seen = now
  }
  assert.deepEqual(texts(spokenLines(full, { done: true })), [
    'Você demorou.', 'A estrada estava fechada', 'Entra logo', 'Está frio.', 'Fechem a porta',
  ])
  // Sem o fim do turno, a última fala espera a frase que diz quem falou.
  assert.equal(seen.length, 5)
  assert.equal(spokenLines(full.slice(0, full.indexOf('grita'))).length, 4)
})

test('linha de travessão fica pronta quando a linha acaba', () => {
  assert.deepEqual(spokenLines('— Vamos — disse Marina. — Agora!'), [])
  const rows = spokenLines('— Vamos — disse Marina. — Agora!\nEla corre.')
  assert.deepEqual(texts(rows), ['Vamos', 'Agora!'])
  assert.equal(rows[1].context, '— Vamos — disse Marina. — Agora!')
  assert.deepEqual(texts(spokenLines('— Vamos — disse Marina.', { done: true })), ['Vamos'])
  // Com aspas na linha, valem as aspas.
  assert.deepEqual(texts(spokenLines('— ela disse "sim" e saiu.\n')), ['sim'])
})

test('duas falas seguidas: a de trás fica pronta sem levar a aspa da próxima', () => {
  const rows = spokenLines('"Abre." "Não abro." Silêncio.')
  assert.deepEqual(texts(rows), ['Abre.', 'Não abro.'])
  assert.equal(rows[0].context, '"Abre."')
  assert.equal(rows[0].key, 'fala:0:Abre.')
  assert.equal(rows[1].key, 'fala:1:Não abro.')
})

test('rótulo curto da fala', () => {
  assert.equal(lineLabel('  Sou   eu. '), '“Sou eu.”')
  assert.equal(
    lineLabel('A estrada estava fechada desde a ponte velha, e ninguém avisou'),
    '“A estrada estava fechada desde a ponte…”',
  )
})

test('a voz da fala vem do segmento do plano que a contém', () => {
  const segments = [
    { text: 'A porta range.', voice: null, emotion: null },
    { text: 'Quem vem lá?', voice: 'clone-mira', emotion: 'tensa' },
    { text: 'pergunta Marina.', voice: null, emotion: null },
  ]
  assert.deepEqual(lineVoiceFromPlan('Quem vem lá?', segments), { voice: 'clone-mira', emotion: 'tensa' })
  // NPC sem voz no card: o servidor junta tudo no narrador.
  assert.deepEqual(
    lineVoiceFromPlan('Sou eu', [{ text: 'Sou eu, diz Tomé.', voice: null, emotion: null }]),
    { voice: null, emotion: null },
  )
  // Fala repetida no trecho: vale a última, que é a desta fala.
  assert.deepEqual(lineVoiceFromPlan('Não.', [
    { text: 'Não.', voice: 'clone-mira', emotion: null },
    { text: 'Tomé cruza os braços. Não. Ele não cede.', voice: null, emotion: null },
  ]), { voice: null, emotion: null })
  assert.deepEqual(lineVoiceFromPlan('x', null), { voice: null, emotion: null })
})

function wav(text) {
  return new Response(new TextEncoder().encode(`RIFF:${text}`), {
    status: 200, headers: { 'content-type': 'audio/wav' },
  })
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 5))

test('plano e áudio de uma fala são pedidos uma vez só', async () => {
  const calls = []
  const once = createSpeechOnce({
    plan: async (text) => {
      calls.push(['plan', text])
      return { segments: [{ text: 'Quem vem lá?', voice: 'clone-mira', emotion: 'tensa' }, { text: 'pergunta Marina.', voice: null }] }
    },
    tts: async (part) => {
      calls.push(['tts', part.text, part.voice])
      return wav(part.text)
    },
  })
  const [line] = spokenLines('A porta range. "Quem vem lá?", pergunta Marina. Fim.')
  const planned = await once.planLine(line)
  assert.deepEqual(planned, { segments: [{ text: 'Quem vem lá?', voice: 'clone-mira', emotion: 'tensa' }] })
  const part = { text: 'Quem vem lá?', voice: 'clone-mira', emotion: 'tensa' }
  const first = await once.tts(part)
  assert.equal(await first.text(), 'RIFF:Quem vem lá?')
  await tick()
  // Durante o turno e depois dele: a mesma fala, de novo, sem pedido novo.
  const [again] = spokenLines('A porta range. "Quem vem lá?", pergunta Marina. Fim.\nOutra linha.', { done: true })
  assert.deepEqual(await once.planLine(again), planned)
  const second = await once.tts(part)
  assert.equal(second.ok, true)
  assert.equal(await second.text(), 'RIFF:Quem vem lá?')
  assert.deepEqual(calls, [
    ['plan', 'A porta range. "Quem vem lá?", pergunta Marina.'],
    ['tts', 'Quem vem lá?', 'clone-mira'],
  ])
  // Outra voz para o mesmo texto é outro áudio.
  await once.tts({ text: 'Quem vem lá?', voice: null })
  assert.equal(calls.length, 3)
  assert.ok(once.audioBytes > 0)
})

test('pedido que falha ou é cortado não fica guardado', async () => {
  let plans = 0
  let audios = 0
  const once = createSpeechOnce({
    plan: async () => {
      plans += 1
      if (plans === 1) throw new Error('fora do ar')
      return { segments: [] }
    },
    tts: async () => {
      audios += 1
      if (audios === 1) {
        // O corpo quebra no meio: o que chegou não serve para tocar depois.
        const body = new ReadableStream({
          start(controller) {
            controller.enqueue(new Uint8Array([1, 2]))
            controller.error(new Error('cortado'))
          },
        })
        return new Response(body, { status: 200 })
      }
      return wav('ok')
    },
  })
  await assert.rejects(once.planText('trecho'))
  assert.deepEqual(await once.planText('trecho'), { segments: [] })
  await once.planText('trecho')
  assert.equal(plans, 2)
  const broken = await once.tts({ text: 'fala' })
  await assert.rejects(broken.arrayBuffer())
  await tick()
  assert.equal(await (await once.tts({ text: 'fala' })).text(), 'RIFF:ok')
  await tick()
  await once.tts({ text: 'fala' })
  assert.equal(audios, 2)
})

test('o guardado respeita o teto: saem os áudios mais antigos', async () => {
  let audios = 0
  const once = createSpeechOnce({
    plan: async () => ({ segments: [] }),
    tts: async (part) => {
      audios += 1
      return wav(part.text)
    },
    maxBytes: 20,
  })
  for (const text of ['aaaa', 'bbbb', 'aaaa', 'cccc']) {
    await once.tts({ text })
    await tick()
  }
  // 'aaaa' foi pedido uma vez; 'cccc' empurrou o mais antigo para fora.
  assert.equal(audios, 3)
  assert.ok(once.audioBytes <= 20)
  await once.tts({ text: 'aaaa' })
  assert.equal(audios, 4)
})

test('a voz da cena fala a linha com a voz do plano dela e reaproveita o áudio', async () => {
  globalThis.window = globalThis.window || new EventTarget()
  const calls = []
  const once = createSpeechOnce({
    plan: async (text) => {
      calls.push(['plan', text])
      return { segments: [{ text: 'Sou eu', voice: 'clone-tome', emotion: null }, { text: 'diz Tomé.', voice: null }] }
    },
    tts: async (part) => {
      calls.push(['tts', part.text, part.voice])
      return wav(part.text)
    },
  })
  const states = []
  const voice = createLineVoice({
    adventureId: 'a1',
    onState: (state, key) => states.push([state, key]),
    deps: {
      ttsStream: once.tts,
      plan: once.planText,
      readAhead: (res) => res,
      readWav: async (response, { onFormat, onSamples }) => {
        await response.arrayBuffer()
        onFormat({ sampleRate: 24000 })
        onSamples(new ArrayBuffer(8))
      },
      createPlayer: ({ onEnded }) => ({ start() {}, write() {}, finish() { setTimeout(onEnded, 0) }, stop() {} }),
    },
  })
  const [line] = spokenLines('"Sou eu", diz Tomé. Ele entra.')
  const speak = () => voice.speak(line.text, { key: line.key, plan: (signal) => once.planLine(line, signal) })
  assert.equal(await speak(), true)
  await tick()
  assert.equal(await speak(), true)
  assert.deepEqual(calls, [['plan', '"Sou eu", diz Tomé.'], ['tts', 'Sou eu', 'clone-tome']])
  assert.deepEqual(states[0], ['loading', 'fala:0:Sou eu'])
})
