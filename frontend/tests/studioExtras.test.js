import assert from 'node:assert/strict'
import test from 'node:test'

import { checkView, keyRows } from '../src/components/studioExtras.js'

test('the check headline says what the stage decided', () => {
  assert.deepEqual(checkView({ stage: 'draft', errors: [], warnings: [] }), { tone: 'ok', headline: 'Rascunho sem erros.', errors: [], warnings: [] })
  assert.equal(checkView({ stage: 'draft', errors: [], warnings: ['a'] }).headline, 'Rascunho sem erros. Veja os avisos.')
  assert.equal(checkView({ stage: 'draft', errors: ['a', 'b'], warnings: [] }).headline, '2 erros no rascunho.')
  const blocked = checkView({ stage: 'publish', errors: ['Mundo: evento citado e não definido: sumiu'], warnings: ['x'] })
  assert.equal(blocked.tone, 'danger')
  assert.equal(blocked.headline, '1 problema impede a publicação.')
  assert.equal(checkView({ stage: 'publish', errors: ['a', 'b'] }).headline, '2 problemas impedem a publicação.')
  assert.equal(checkView({ stage: 'publish', errors: [], warnings: [] }).headline, 'Pronto para publicar.')
  assert.equal(checkView({ stage: 'publish', errors: [], warnings: ['x'] }).tone, 'warn')
  assert.equal(checkView(null), null)
})

test('keys list active ones first with their use and revocation', () => {
  const rows = keyRows([
    { id: 'r', label: 'antiga', prefix: 'aidl_zzzz', created_at: '2026-01-02T10:00:00Z', revoked_at: '2026-02-03T10:00:00Z' },
    { id: 'a', label: '', prefix: 'aidl_abcd', created_at: '2026-03-04T10:00:00Z', last_used_at: null, revoked_at: null },
    { id: 'b', label: 'editor', prefix: 'aidl_efgh', created_at: '2026-03-05T23:30:00Z', last_used_at: '2026-03-06T01:00:00Z', revoked_at: null },
  ])
  assert.deepEqual(rows, [
    { id: 'a', title: 'Chave sem nome', detail: 'aidl_abcd… · criada em 04/03/2026 · nunca usada', active: true },
    { id: 'b', title: 'editor', detail: 'aidl_efgh… · criada em 05/03/2026 · último uso em 06/03/2026', active: true },
    { id: 'r', title: 'antiga', detail: 'aidl_zzzz… · criada em 02/01/2026 · revogada em 03/02/2026', active: false },
  ])
  assert.deepEqual(keyRows(undefined), [])
})
