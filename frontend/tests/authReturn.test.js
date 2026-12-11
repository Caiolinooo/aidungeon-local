import test from 'node:test'
import assert from 'node:assert/strict'
import { loginState, returnPath } from '../src/components/authReturn.js'

test('invite link is kept as the place to return to after login', () => {
  assert.equal(returnPath({ pathname: '/entrar/ABC123', search: '', hash: '' }), '/entrar/ABC123')
  assert.equal(returnPath({ pathname: '/play/7', search: '?x=1', hash: '#fim' }), '/play/7?x=1#fim')
  assert.deepEqual(loginState({ pathname: '/entrar/ABC123' }), { from: '/entrar/ABC123' })
})

test('login never returns to itself, to the home state or to another site', () => {
  assert.equal(returnPath(undefined), '/')
  assert.equal(returnPath('/login'), '/')
  assert.equal(returnPath('/login?next=/x'), '/')
  assert.equal(returnPath('//evil.example/entrar/ABC'), '/')
  assert.equal(returnPath('https://evil.example/'), '/')
  assert.equal(returnPath('/\\evil.example'), '/')
  assert.equal(loginState({ pathname: '/' }), undefined)
  assert.equal(loginState({ pathname: '/login' }), undefined)
})
