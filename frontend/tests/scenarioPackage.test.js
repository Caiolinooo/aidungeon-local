import test from 'node:test'
import assert from 'node:assert/strict'

import {
  PACKAGE_TEXT, duplicatedNote, importedNote, isZipPackage, mediaLine, packageWarnings,
} from '../src/components/scenarioPackage.js'
import { worldsForHome } from '../src/pages/homeEntry.js'

test('pacote do cenário: zip vai para a rota de arquivo, JSON para a antiga', () => {
  assert.equal(isZipPackage({ name: 'Costa.aidl-cenario.zip', type: '' }), true)
  assert.equal(isZipPackage({ name: 'pacote', type: 'application/zip' }), true)
  assert.equal(isZipPackage({ name: 'costa.aidl-cenario.json', type: 'application/json' }), false)
  assert.equal(isZipPackage(null), false)
  assert.match(PACKAGE_TEXT, /imagens das fichas, a capa, a trilha/)
  assert.match(PACKAGE_TEXT, /pessoa real ficam de fora/)
})

test('pacote do cenário: resumo do que veio e do que ficou de fora', () => {
  const report = {
    title: 'Costa Cinzenta', counts: { images: 2, tracks: 1, voices: 1, cover: 1 },
    warnings: ['A faixa "Maré" não pôde ser lida e ficou de fora.'],
    omitted: [
      { kind: 'image', card: 'Ada Vane', reason: 'private_identity' },
      { kind: 'voice', name: 'Guia', reason: 'foreign_owner' },
      { kind: 'cover', reason: 'missing_file' },
      { kind: 'coisa', reason: 'motivo_novo' },
    ],
  }
  assert.equal(mediaLine(report), '2 imagens, capa, 1 faixa, 1 voz')
  assert.equal(importedNote(report), '"Costa Cinzenta" foi criado com 2 imagens, capa, 1 faixa, 1 voz.')
  assert.deepEqual(packageWarnings(report), [
    'A faixa "Maré" não pôde ser lida e ficou de fora.',
    'Imagem (Ada Vane) ficou de fora: pessoa real ou identidade privada.',
    'Voz (Guia) ficou de fora: clone de voz de outra conta.',
    'Capa ficou de fora: arquivo não estava no disco.',
    'coisa ficou de fora: motivo_novo.',
  ])
  assert.equal(duplicatedNote(report), 'Cenário duplicado. 5 itens ficaram de fora da cópia.')
  assert.equal(duplicatedNote({ counts: {} }), 'Cenário duplicado.')
  assert.equal(duplicatedNote({ omitted: [{ kind: 'voice', reason: 'foreign_owner' }] }),
    'Cenário duplicado. 1 item ficou de fora da cópia.')
  assert.equal(importedNote({ title: 'Só texto' }), '"Só texto" foi criado.')
  assert.equal(mediaLine(null), '')
  assert.deepEqual(packageWarnings(undefined), [])
})

test('Home: a capa do próprio cenário aparece quando não há publicação com capa', () => {
  const scenarios = [
    { id: 's1', title: 'Restaurado', cover_image: '/api/media/covers/abc' },
    { id: 's2', title: 'Publicado', cover_image: '/api/media/covers/velha' },
    { id: 's3', title: 'Sem capa' },
    { id: 's4', title: 'Capa estranha', cover_image: 'javascript:alert(1)' },
  ]
  const publications = [{ id: 'p1', kind: 'scenario', source_id: 's2', cover_image: '/api/media/covers/nova', updated_at: '2026-12-01' }]
  const covers = Object.fromEntries(worldsForHome({ scenarios, publications }).map((w) => [w.id, w.cover]))
  assert.deepEqual(covers, { s1: '/api/media/covers/abc', s2: '/api/media/covers/nova', s3: '', s4: '' })
})
