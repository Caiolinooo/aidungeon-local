import assert from 'node:assert/strict'
import test from 'node:test'

import {
  addRow, addSubRow, armsAutosave, autosaveStep, blankObject, blankValue, neverSaved, fieldLabel, fieldText, getPath, moveRow, optionLabel,
  parseField, refOptions, refsOptions, removeRow, renameRecent, resolveRecents, rowFields, rowSubFields, rowTitle,
  saveLabel, sectionOptions, setPath, setSection, switchVariant, toggleRef, touchRecent, updateRow, variantOf,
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

// Recorte do esquema que o servidor manda para condições e efeitos de gatilho.
const OP = { key: 'op', type: 'text', label: 'Comparação', options: ['', 'eq', 'gte'], option_labels: { '': 'padrão', eq: 'igual a', gte: 'a partir de' } }
const WHEN = {
  key: 'when', type: 'rows', max_rows: 3, variant_key: 'fact', variant_label: 'Condição',
  variants: [
    { value: 'hp', label: 'Vida', fields: [OP, { key: 'value', type: 'number', label: 'Valor' }] },
    { value: 'flag', label: 'Marca', fields: [{ key: 'name', type: 'text', max_chars: 60 }, OP, { key: 'value', type: 'scalar' }] },
    { value: 'quest', label: 'Estado de missão', fields: [{ key: 'quest_id', type: 'text', ref: 'quests' }, { key: 'value', type: 'text', options: ['planned', 'completed'] }] },
    { value: 'in_combat', label: 'Em combate', fields: [{ key: 'value', type: 'bool', default: true }] },
  ],
}
const APPLY = {
  key: 'apply', type: 'rows', variant_key: 'type', default_variant: 'quest',
  variants: [
    { value: 'quest', label: 'Mudar missão', fields: [{ key: 'quest_id', type: 'text' }, { key: 'status', type: 'text', options: ['', 'completed'] }] },
    { value: 'xp', label: 'Dar experiência', fields: [{ key: 'amount', type: 'number' }] },
  ],
}

test('a typed row shows the fields of the kind it says, plus the keys the schema does not know', () => {
  assert.equal(variantOf(WHEN, { fact: 'flag', name: 'porta' }), 'flag')
  assert.deepEqual(rowSubFields(WHEN, { fact: 'flag', name: 'porta' }).map((field) => field.key), ['name', 'op', 'value'])
  // Chave que o esquema não conhece continua à vista, no fim.
  assert.deepEqual(rowSubFields(WHEN, { fact: 'hp', value: 3, nota: 'x' }).map((field) => [field.key, field.type, !!field.extra]), [
    ['op', 'text', false], ['value', 'number', false], ['nota', 'text', true],
  ])
  // Fato que o esquema não descreve: os campos saem do que a linha tem.
  assert.deepEqual(rowSubFields(WHEN, { fact: 'lua', fase: 2 }).map((field) => [field.key, field.type]), [['fase', 'number']])
  // Efeito sem `type` é o de missão; lista simples usa `fields`.
  assert.equal(variantOf(APPLY, { status: 'completed' }), 'quest')
  assert.deepEqual(rowSubFields(APPLY, { status: 'completed' }).map((field) => field.key), ['quest_id', 'status'])
  assert.equal(variantOf(WHEN, {}), 'hp')
  assert.deepEqual(rowSubFields({ type: 'rows', fields: [{ key: 'name', type: 'text' }] }, { name: 'x', id: 's1' }).map((field) => field.key), ['name'])
})

test('changing the kind keeps only what the new kind also accepts', () => {
  const row = { fact: 'hp', op: 'gte', value: 5 }
  // Vida → marca: a comparação serve; o número também vale como valor de marca.
  assert.deepEqual(switchVariant(WHEN, row, 'flag'), { fact: 'flag', op: 'gte', value: 5 })
  // Vida → estado de missão: 5 não é um estado, sai; a comparação não existe lá.
  assert.deepEqual(switchVariant(WHEN, row, 'quest'), { fact: 'quest' })
  assert.deepEqual(switchVariant(WHEN, { fact: 'quest', quest_id: 'q1', value: 'completed' }, 'in_combat'), { fact: 'in_combat' })
  assert.deepEqual(switchVariant(APPLY, { status: 'completed', quest_id: 'q1' }, 'xp'), { type: 'xp' })
  assert.deepEqual(row, { fact: 'hp', op: 'gte', value: 5 })
})

test('new rows start on the first kind and stop at the limit', () => {
  assert.deepEqual(addSubRow(WHEN, undefined), [{ fact: 'hp' }])
  const full = [{ fact: 'hp' }, { fact: 'hp' }, { fact: 'hp' }]
  assert.equal(addSubRow(WHEN, full), full)
  assert.deepEqual(addSubRow({ type: 'rows', fields: [{ key: 'name', type: 'text' }] }, [{ name: 'a' }]), [{ name: 'a' }, {}])
})

test('a new object starts with every field of its shape', () => {
  const reward = { key: 'reward', type: 'object', fields: [{ key: 'gold', type: 'number' }, { key: 'items', type: 'rows', fields: [] }] }
  assert.deepEqual(blankObject(reward), { gold: 0, items: [] })
  assert.equal(blankValue({ type: 'bool', default: true }), true)
  assert.equal(blankValue({ type: 'bool' }), false)
  assert.deepEqual(blankValue({ type: 'refs' }), [])
  assert.equal(blankValue({ type: 'text' }), '')
})

test('a flag value keeps its type: true or false, number or text', () => {
  const field = { key: 'value', type: 'scalar', max_chars: 6 }
  assert.deepEqual(parseField(field, ' verdadeiro '), { value: true })
  assert.deepEqual(parseField(field, 'false'), { value: false })
  assert.deepEqual(parseField(field, '-3'), { value: -3 })
  assert.deepEqual(parseField(field, '2,5'), { value: 2.5 })
  assert.deepEqual(parseField(field, 'aberta de novo'), { value: 'aberta' })
  assert.deepEqual(parseField(field, '   '), { value: undefined })
  assert.equal(fieldText(field, true), 'verdadeiro')
  assert.equal(fieldText(field, false), 'falso')
  assert.equal(fieldText(field, 3), '3')
  assert.equal(fieldText(field, 'aberta'), 'aberta')
})

test('choices use the translated label when the schema sends one', () => {
  assert.equal(optionLabel(OP, 'gte'), 'a partir de')
  assert.equal(optionLabel(OP, ''), 'padrão')
  assert.equal(optionLabel({ options: ['', 'win'] }, 'win'), 'win')
  assert.equal(optionLabel({ options: ['', 'win'] }, ''), 'nenhum')
})

test('required quests are picked from the other quests and capped', () => {
  const world = { quests: [{ id: 'chave', title: 'Achar a chave' }, { id: 'porta', title: 'Abrir a porta' }, { title: 'Sem id' }] }
  // A própria missão não aparece; quem não tem identificador não pode ser exigida.
  assert.deepEqual(refsOptions(world, 'quests', ['chave'], 'porta'), [
    { value: 'chave', label: 'Achar a chave', checked: true, missing: false },
  ])
  // Id marcado que sumiu do mundo continua na lista, para ser desmarcado.
  assert.deepEqual(refsOptions(world, 'quests', ['sumida'], 'porta').map((row) => [row.value, row.checked, row.missing]), [
    ['chave', false, false], ['sumida', true, true],
  ])
  assert.deepEqual(refsOptions(world, 'quests', undefined, ''), [
    { value: 'chave', label: 'Achar a chave', checked: false, missing: false },
    { value: 'porta', label: 'Abrir a porta', checked: false, missing: false },
  ])
  assert.deepEqual(toggleRef(['chave'], 'porta'), ['chave', 'porta'])
  assert.deepEqual(toggleRef(['chave', 'porta'], 'chave'), ['porta'])
  const two = ['a', 'b']
  assert.equal(toggleRef(two, 'c', 2), two)
  assert.deepEqual(toggleRef(two, 'a', 2), ['b'])
  assert.deepEqual(toggleRef(undefined, 'a'), ['a'])
})

test('a visual edit turns autosave on from the saved state, after an error, or on a world never saved', () => {
  // Edição a partir do que está gravado: liga.
  assert.equal(armsAutosave({ dirty: false, saveError: '', saved: '{"rules":"d20"}' }), true)
  // Exemplo carregado ou JSON colado por cima de um mundo gravado: só quando o autor mandar.
  assert.equal(armsAutosave({ dirty: true, saveError: '', saved: '{"rules":"d20"}' }), false)
  // O autor está corrigindo o que o servidor recusou: liga de novo.
  assert.equal(armsAutosave({ dirty: true, saveError: 'items[0].name: obrigatório', saved: '{"rules":"d20"}' }), true)
  // Mundo que nunca foi salvo: a primeira gravação também sai sozinha.
  assert.equal(armsAutosave({ dirty: true, saveError: '', saved: '{}' }), true)
  assert.equal(neverSaved('{}'), true)
  assert.equal(neverSaved(' {} '), true)
  assert.equal(neverSaved('{"rules":"d20"}'), false)
  // Sem o JSON gravado (ainda carregando) ninguém decide que o mundo é novo.
  assert.equal(neverSaved(null), false)
  assert.equal(neverSaved(undefined), false)
})

test('after another tab saved first, nothing is sent until the editor reloads', () => {
  const state = { dirty: true, armed: true, saving: false, canSave: true }
  assert.equal(autosaveStep(state), 'save')
  assert.equal(autosaveStep({ ...state, blocked: true }), 'idle')
  assert.equal(autosaveStep({ ...state, armed: false, blocked: true }), 'idle')
})
