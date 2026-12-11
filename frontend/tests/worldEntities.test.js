import assert from 'node:assert/strict'
import test from 'node:test'

import {
  addRow, autosaveStep, fieldLabel, fieldText, getPath, moveRow, parseField, refOptions, removeRow, renameRecent,
  resolveRecents, rowFields, rowTitle, saveLabel, sectionOptions, setPath, setSection, touchRecent, updateRow,
} from '../src/components/worldEntities.js'

const ITEMS = {
  key: 'items', label: 'Itens', kind: 'list', name_field: 'name', max_rows: 3,
  fields: [{ key: 'name', type: 'text', max_chars: 8 }, { key: 'value', type: 'number' }, { key: 'bonuses', type: 'json' }],
}
const TASKS = { key: 'ai_tasks', label: 'Instruções por tarefa', kind: 'dict', fields: [{ key: 'story', type: 'text' }, { key: 'image.npc', type: 'text' }] }
const SCHEMA = { sections: [{ key: 'narrator', label: 'Narrador', kind: 'text' }, ITEMS, TASKS, { key: 'mods', label: 'Mods', kind: 'managed' }] }
const WORLD = { narrator: 'Chove.', items: [{ name: 'Amuleto', value: 3 }, { name: 'Carta', peso: 1 }] }

test('sections show how much each one already holds', () => {
  assert.deepEqual(sectionOptions(SCHEMA, WORLD).map((row) => row.label), ['Narrador •', 'Itens (2)', 'Instruções por tarefa', 'Mods'])
  assert.deepEqual(sectionOptions(null, WORLD), [])
})

test('rows are added, renamed, reordered and removed without touching the original', () => {
  const added = addRow(WORLD, ITEMS)
  assert.equal(added.index, 2)
  assert.deepEqual(added.config.items[2], { name: '' })
  assert.match(addRow(added.config, ITEMS).error, /no máximo 3/)
  assert.equal(WORLD.items.length, 2)

  // Renomear para vazio mantém a linha; outro campo vazio some do JSON.
  const renamed = updateRow(WORLD, ITEMS, 0, 'name', '')
  assert.deepEqual(renamed.items[0], { name: '', value: 3 })
  assert.deepEqual(updateRow(WORLD, ITEMS, 0, 'value', undefined).items[0], { name: 'Amuleto' })
  assert.equal(rowTitle(ITEMS, renamed.items[0], 0), 'Sem nome (1)')
  assert.equal(rowTitle(ITEMS, WORLD.items[1], 1), 'Carta')

  const moved = moveRow(WORLD, 'items', 0, 1)
  assert.deepEqual([moved.index, moved.config.items.map((row) => row.name)], [1, ['Carta', 'Amuleto']])
  assert.equal(moveRow(WORLD, 'items', 0, -1).config, WORLD)
  assert.deepEqual(removeRow(WORLD, 'items', 0).items, [{ name: 'Carta', peso: 1 }])
  assert.equal('items' in removeRow({ items: [{ name: 'x' }] }, 'items', 0), false)
})

test('a row shows schema fields plus the extra keys it already has', () => {
  assert.deepEqual(rowFields(ITEMS, WORLD.items[1]).map((field) => [field.key, field.type]), [
    ['name', 'text'], ['value', 'number'], ['bonuses', 'json'], ['peso', 'number'],
  ])
  assert.equal(fieldLabel({ key: 'name' }), 'Nome')
  assert.equal(fieldLabel({ key: 'story', label: 'Narração' }), 'Narração')
  assert.equal(fieldLabel({ key: 'peso' }), 'peso')
})

test('dotted keys read and write nested values and prune what empties', () => {
  const tasks = setPath(setPath({}, 'story', 'Curto.'), 'image.npc', 'Aquarela.')
  assert.deepEqual(tasks, { story: 'Curto.', image: { npc: 'Aquarela.' } })
  assert.equal(getPath(tasks, 'image.npc'), 'Aquarela.')
  assert.equal(getPath(tasks, 'image.area'), undefined)
  assert.deepEqual(setPath(tasks, 'image.npc', ''), { story: 'Curto.' })
  assert.deepEqual(setSection({ narrator: 'x', rules: 'd20' }, 'narrator', ''), { rules: 'd20' })
  assert.deepEqual(setSection({}, 'ai_tasks', tasks).ai_tasks, tasks)
})

test('typed fields parse what was typed or explain the problem', () => {
  assert.deepEqual(parseField({ type: 'number' }, '2,5'), { value: 2.5 })
  assert.deepEqual(parseField({ type: 'number' }, ' '), { value: undefined })
  assert.equal(parseField({ type: 'number' }, 'dois').error, 'Use um número.')
  assert.deepEqual(parseField({ type: 'tags' }, 'fogo, gelo,, '), { value: ['fogo', 'gelo'] })
  assert.deepEqual(parseField({ type: 'json' }, '[{"a": 1}]'), { value: [{ a: 1 }] })
  assert.match(parseField({ type: 'json' }, '[{').error, /^JSON inválido/)
  assert.deepEqual(parseField({ type: 'text', max_chars: 4 }, 'Amuleto'), { value: 'Amul' })
  assert.equal(fieldText({ type: 'tags' }, ['a', 'b']), 'a, b')
  assert.equal(fieldText({ type: 'json' }, { a: 1 }), '{\n  "a": 1\n}')
  assert.equal(fieldText({ type: 'number' }, undefined), '')
})

test('reference fields list the rows of the other section and keep an unknown value', () => {
  const world = { factions: [{ id: 'guarda', name: 'Guarda do Cais' }, { name: 'Contrabandistas' }, {}] }
  assert.deepEqual(refOptions(world, 'factions', 'sumida'), [
    { value: 'guarda', label: 'Guarda do Cais' }, { value: 'Contrabandistas', label: 'Contrabandistas' },
    { value: 'sumida', label: 'sumida' },
  ])
  assert.deepEqual(refOptions({}, 'factions', ''), [])
})

test('the save indicator and autosave follow the edit state', () => {
  assert.deepEqual(saveLabel({ dirty: false }), { text: 'salvo', tone: 'ok' })
  assert.deepEqual(saveLabel({ dirty: true }), { text: 'alterações não salvas', tone: 'warn' })
  assert.deepEqual(saveLabel({ dirty: true, saving: true }), { text: 'salvando…', tone: 'busy' })
  assert.deepEqual(saveLabel({ dirty: true, error: 'items[2].name: obrigatório' }), { text: 'não salvou: items[2].name: obrigatório', tone: 'danger' })
  assert.equal(autosaveStep({ dirty: true, armed: true, saving: false, canSave: true }), 'save')
  assert.equal(autosaveStep({ dirty: true, armed: true, saving: true, canSave: true }), 'wait')
  // JSON colado ou exemplo carregado: só salva quando o autor mandar.
  assert.equal(autosaveStep({ dirty: true, armed: false, saving: false, canSave: true }), 'manual')
  assert.equal(autosaveStep({ dirty: false, armed: true, saving: false, canSave: true }), 'idle')
  assert.equal(autosaveStep({ dirty: true, armed: true, saving: false, canSave: false }), 'idle')
})

test('recents keep the newest first, follow renames and drop what no longer exists', () => {
  let recents = []
  recents = touchRecent(recents, { section: 'items', name: 'Amuleto' })
  recents = touchRecent(recents, { section: 'narrator' })
  recents = touchRecent(recents, { section: 'items', name: 'Carta' })
  recents = touchRecent(recents, { section: 'items', name: 'Amuleto' })
  assert.deepEqual(recents.map((item) => item.name || item.section), ['Amuleto', 'Carta', 'narrator'])
  assert.equal(touchRecent(recents, { section: 'x' }, 2).length, 2)

  recents = renameRecent(recents, 'items', 'Carta', 'Carta selada')
  const world = { ...WORLD, items: [{ name: 'Carta selada' }, { name: 'Amuleto' }] }
  assert.deepEqual(resolveRecents(recents, world, SCHEMA), [
    { section: 'items', index: 1, label: 'Itens › Amuleto' },
    { section: 'items', index: 0, label: 'Itens › Carta selada' },
    { section: 'narrator', index: -1, label: 'Narrador' },
  ])
  assert.deepEqual(resolveRecents(recents, { items: [] }, SCHEMA).map((row) => row.label), ['Narrador'])
  assert.deepEqual(resolveRecents([{ section: 'sumiu' }], world, SCHEMA), [])
})
