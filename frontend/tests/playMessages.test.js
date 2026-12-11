import test from 'node:test'
import assert from 'node:assert/strict'
import {
  BUSY_TEXT, DOWN_TEXT, KEPT_TEXT, RECORDED_TEXT, copyPlayPath, friendlyTurnError, turnErrorKind,
} from '../src/components/playMessages.js'

test('geração em curso vira aviso em português, pelo código ou pela mensagem', () => {
  const byCode = friendlyTurnError('a generation is already running for this adventure',
    { status: 409, code: 'generation_in_progress' }, { hasText: true })
  assert.equal(byCode.text, 'Aguarde, o narrador ainda está escrevendo.')
  assert.equal(byCode.text, BUSY_TEXT)
  assert.equal(byCode.keepText, true)
  assert.equal(turnErrorKind('a generation is already running for this adventure'), 'busy')
  // O servidor agora responde em português; sem código, o texto novo também vale.
  assert.equal(turnErrorKind('Já há uma geração em andamento nesta aventura.'), 'busy')
})

test('narrador fora do ar: avisa e diz que o texto ficou no campo', () => {
  const view = friendlyTurnError('llm unreachable: ConnectError', { code: 'unreachable' }, { hasText: true })
  assert.equal(view.text, 'O narrador está indisponível agora. Seu texto continua no campo.')
  assert.equal(view.text, `${DOWN_TEXT} ${KEPT_TEXT}`)
  assert.equal(view.keepText, true)
  // Stream que só manda a mensagem (sem código) também é reconhecido.
  assert.equal(turnErrorKind('llm unreachable: ReadTimeout', {}), 'down')
  assert.equal(turnErrorKind({ message: 'LLM service unavailable', code: 'llm_unreachable' }), 'down')
  assert.equal(turnErrorKind('IA fora do ar: ReadTimeout', {}), 'down')
  assert.equal(turnErrorKind('A IA está indisponível agora.'), 'down')
})

test('Continuar sem texto não promete texto no campo', () => {
  const view = friendlyTurnError('llm unreachable: ConnectError', { code: 'unreachable' })
  assert.equal(view.text, 'O narrador está indisponível agora.')
  assert.equal(view.keepText, false)
})

test('outras falhas passam como vieram; sem mensagem, texto padrão', () => {
  assert.deepEqual(friendlyTurnError('Ouro insuficiente: precisa de 5, tem 2.', { code: 'rules_refused' }),
    { kind: '', text: 'Ouro insuficiente: precisa de 5, tem 2.', keepText: false })
  assert.equal(friendlyTurnError(new Error('falhou')).text, 'falhou')
  assert.equal(friendlyTurnError(null).text, 'A geração falhou')
})

test('ação que o servidor já guardou: o texto sai do campo e o aviso manda continuar', () => {
  const view = friendlyTurnError('llm unreachable: ConnectError', { code: 'unreachable' }, { hasText: true, recorded: true })
  assert.equal(view.text, `${DOWN_TEXT} ${RECORDED_TEXT}`)
  assert.equal(view.text,
    'O narrador está indisponível agora. Sua ação ficou registrada: toque em Continuar quando ele voltar.')
  assert.equal(view.keepText, false)
  const other = friendlyTurnError('llm timeout after 120s', { code: 'llm_timeout' }, { hasText: true, recorded: true })
  assert.equal(other.text, `llm timeout after 120s. ${RECORDED_TEXT}`)
  assert.equal(other.keepText, false)
})

test('duplicar campanha leva para a cópia', () => {
  assert.equal(copyPlayPath({ id: 'abc123', title: 'Ilha (cópia)' }), '/play/abc123')
  assert.equal(copyPlayPath({ title: 'sem id' }), '')
  assert.equal(copyPlayPath(null), '')
})
