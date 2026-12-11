import assert from 'node:assert/strict'
import test from 'node:test'
import {
  ASK_HISTORY, ASK_MAX_ANSWER, ASK_MAX_QUESTION, askHistory, askQuestion, askSession,
  clearAskSession, conversationTabs, rememberExchange, starterChips,
} from '../src/components/askNarrator.js'

test('a conversa com o narrador fica só na sessão, por aventura', () => {
  clearAskSession()
  assert.deepEqual(askSession('a1'), [])
  rememberExchange('a1', '  Como rolo um teste? ', ' Com um d20. ')
  rememberExchange('a2', 'Quem é Ana?', 'A ferreira.')
  assert.deepEqual(askSession('a1'), [{ question: 'Como rolo um teste?', answer: 'Com um d20.' }])
  assert.equal(askSession('a2').length, 1)
  // Resposta vazia (erro) não entra na conversa.
  rememberExchange('a1', 'E agora?', '   ')
  assert.equal(askSession('a1').length, 1)
  clearAskSession('a1')
  assert.deepEqual(askSession('a1'), [])
  assert.equal(askSession('a2').length, 1)
  clearAskSession()
  assert.deepEqual(askSession('a2'), [])
})

test('a sessão guarda um número limitado de trocas', () => {
  clearAskSession()
  for (let i = 0; i < 60; i += 1) rememberExchange('a', `p${i}`, `r${i}`)
  const rows = askSession('a')
  assert.equal(rows.length, 40)
  assert.equal(rows.at(-1).question, 'p59')
  clearAskSession()
})

test('o contexto enviado leva só as últimas trocas, nos limites do servidor', () => {
  const rows = Array.from({ length: 9 }, (_, i) => ({ question: `p${i}`, answer: `r${i}` }))
  const sent = askHistory([...rows, { question: 'sem resposta', answer: '' }])
  assert.equal(sent.length, ASK_HISTORY)
  assert.deepEqual(sent.at(-1), { question: 'p8', answer: 'r8' })
  const long = askHistory([{ question: 'q'.repeat(900), answer: 'a'.repeat(5000) }])[0]
  assert.equal(long.question.length, ASK_MAX_QUESTION)
  assert.equal(long.answer.length, ASK_MAX_ANSWER)
  assert.deepEqual(askHistory(null), [])
})

test('a pergunta é aparada e limitada', () => {
  assert.equal(askQuestion('  O que\n aconteceu?  '), 'O que aconteceu?')
  assert.equal(askQuestion('   '), '')
  assert.equal(askQuestion('x'.repeat(700)).length, ASK_MAX_QUESTION)
  assert.equal(askQuestion(null), '')
})

test('abas do painel: NPC e narrador com retrato, só narrador pelo menu', () => {
  assert.deepEqual(conversationTabs(null), [{ key: 'ask', label: 'Perguntar ao narrador' }])
  assert.deepEqual(conversationTabs({ id: 'c1', title: 'Ana, a ferreira' }), [
    { key: 'talk', label: 'Conversa com Ana' },
    { key: 'ask', label: 'Perguntar ao narrador' },
  ])
})

test('frases de abertura viram no máximo três chips distintos', () => {
  assert.deepEqual(
    starterChips(['  Oi,  Ana. ', 'Oi, Ana.', '', 'Tem um minuto?', 'x'.repeat(200), 'Preciso de ajuda.', 'sobra']),
    ['Oi, Ana.', 'Tem um minuto?', 'Preciso de ajuda.'],
  )
  assert.deepEqual(starterChips(undefined), [])
})
