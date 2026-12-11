// Lógica pura do editor visual do mundo. O esquema vem do servidor
// (GET /scenarios/world/schema); aqui ficam as operações sobre o JSON.

const FIELD_LABELS = {
  id: 'Identificador', name: 'Nome', title: 'Título', description: 'Descrição', category: 'Categoria',
  slot: 'Espaço de equipamento', bonuses: 'Bônus', gold: 'Ouro', stock: 'Estoque', faction: 'Facção',
  qty: 'Quantidade', price: 'Preço', xp: 'Experiência ao concluir', delivery: 'Entrega a NPC',
  npc: 'Entregar a', item: 'Item pedido', rep: 'Reputação inicial', status: 'Estado', stages: 'Estágios',
  progress_target: 'Meta de progresso', members: 'Membros', backstory: 'História', traits: 'Traços',
  attributes: 'Atributos', items: 'Itens', instructions: 'Instruções', npc_instructions: 'Instruções para NPCs',
  difficulty: 'Dificuldade', permadeath: 'Morte definitiva', min: 'A partir de', max: 'Máximo',
  initial: 'Valor inicial', recharge: 'Recarga', color: 'Cor', usage: 'Uso', region: 'Região', realm: 'Reino',
  hostile: 'Hostil', weight: 'Peso', theme: 'Tema', secrets: 'Segredos', beats: 'O que acontece',
  target_turns: 'Duração em turnos', when: 'Quando', apply: 'Efeitos', recurring: 'Repete', known: 'Conhecido',
  strength: 'Força', trigger: 'Palavra de ativação', min_level: 'Nível mínimo', cooldown: 'Espera', value: 'Valor',
  tier: 'Raridade', text: 'Texto para ler', narrative: 'Como aparece na história', powers: 'Poderes',
  skills: 'Perícias', resources: 'Recursos', kinds: 'Tipos', bonus: 'Bônus', creature: 'Criatura',
  toughness: 'Resistência', conclusion: 'Desfecho', min_quests: 'Missões antes de revelar',
  dice: 'Dado', ability: 'Atributo', skill: 'Perícia', heal: 'Cura', damage_type: 'Tipo de dano',
}

export function fieldLabel(field) {
  return field.label || FIELD_LABELS[field.key] || field.key
}

export function inferType(value) {
  if (typeof value === 'boolean') return 'bool'
  if (typeof value === 'number') return 'number'
  if (typeof value === 'string') return 'text'
  if (Array.isArray(value) && value.length > 0 && value.every((item) => typeof item === 'string')) return 'tags'
  return 'json'
}

function isEmpty(value) {
  return value === undefined || value === null || value === ''
    || (Array.isArray(value) && value.length === 0)
    || (typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length === 0)
}

/** Lê "image.npc" dentro de { image: { npc } }. */
export function getPath(obj, key) {
  let node = obj
  for (const part of String(key).split('.')) {
    if (!node || typeof node !== 'object' || Array.isArray(node)) return undefined
    node = node[part]
  }
  return node
}

/** Cópia de `obj` com o campo trocado. Valor vazio tira a chave (e o pai que ficar vazio). */
export function setPath(obj, key, value, { keepEmpty = false } = {}) {
  const [head, ...rest] = String(key).split('.')
  const next = { ...(obj && typeof obj === 'object' && !Array.isArray(obj) ? obj : {}) }
  const inner = rest.length ? setPath(next[head], rest.join('.'), value, { keepEmpty }) : value
  if (isEmpty(inner) && !(keepEmpty && rest.length === 0)) delete next[head]
  else next[head] = inner
  return next
}

/** Troca uma seção inteira; seção vazia sai do JSON. */
export function setSection(config, key, value) {
  const next = { ...config }
  if (isEmpty(value)) delete next[key]
  else next[key] = value
  return next
}

function rowsOf(config, key) {
  const rows = config ? config[key] : null
  return Array.isArray(rows) ? rows : []
}

/** Seções para o seletor, com a contagem do que já existe. */
export function sectionOptions(schema, config) {
  return ((schema && schema.sections) || []).map((section) => {
    const value = config ? config[section.key] : undefined
    const count = section.kind === 'list' ? rowsOf(config, section.key).length : isEmpty(value) ? 0 : 1
    const mark = section.kind === 'list' ? (count ? ` (${count})` : '') : count ? ' •' : ''
    return { key: section.key, label: `${section.label || section.key}${mark}`, count }
  })
}

/** Campos de uma linha: os do esquema e as chaves extras que a linha já tem. */
export function rowFields(section, row) {
  const fields = [...((section && section.fields) || [])]
  const known = new Set(fields.map((field) => field.key.split('.')[0]))
  if (row && typeof row === 'object' && !Array.isArray(row)) {
    for (const [key, value] of Object.entries(row)) {
      if (!known.has(key)) fields.push({ key, type: inferType(value), extra: true })
    }
  }
  return fields
}

export function rowTitle(section, row, index) {
  const name = row && typeof row === 'object' ? row[section.name_field] || row.name || row.title || row.id : row
  const text = typeof name === 'string' ? name.trim() : ''
  return text || `Sem nome (${index + 1})`
}

/** Linha nova no fim. Devolve { config, index } ou { error } quando a seção está cheia. */
export function addRow(config, section) {
  const rows = rowsOf(config, section.key)
  if (section.max_rows && rows.length >= section.max_rows) {
    return { error: `Esta seção aceita no máximo ${section.max_rows}.` }
  }
  const row = section.name_field ? { [section.name_field]: '' } : {}
  return { config: { ...config, [section.key]: [...rows, row] }, index: rows.length }
}

export function removeRow(config, key, index) {
  return setSection(config, key, rowsOf(config, key).filter((_, i) => i !== index))
}

/** Sobe (-1) ou desce (+1) uma linha. Devolve { config, index } com a posição nova. */
export function moveRow(config, key, index, delta) {
  const rows = [...rowsOf(config, key)]
  const target = index + delta
  if (index < 0 || index >= rows.length || target < 0 || target >= rows.length) return { config, index }
  ;[rows[index], rows[target]] = [rows[target], rows[index]]
  return { config: { ...config, [key]: rows }, index: target }
}

/** Troca um campo de uma linha. O nome fica mesmo vazio, para a linha não sumir ao renomear. */
export function updateRow(config, section, index, fieldKey, value) {
  const rows = rowsOf(config, section.key).map((row, i) => (
    i === index ? setPath(row, fieldKey, value, { keepEmpty: fieldKey === section.name_field }) : row
  ))
  return { ...config, [section.key]: rows }
}

/** Texto que o campo mostra para tipos que se editam como texto. */
export function fieldText(field, value) {
  if (value === undefined || value === null) return ''
  if (field.type === 'scalar' && typeof value === 'boolean') return value ? 'verdadeiro' : 'falso'
  if (field.type === 'tags') return Array.isArray(value) ? value.join(', ') : String(value)
  if (field.type === 'json') return JSON.stringify(value, null, 2)
  return String(value)
}

/** Converte o que foi digitado. Devolve { value } ou { error }. */
export function parseField(field, text) {
  const raw = String(text ?? '')
  if (field.type === 'number') {
    if (!raw.trim()) return { value: undefined }
    const number = Number(raw.replace(',', '.'))
    return Number.isFinite(number) ? { value: number } : { error: 'Use um número.' }
  }
  if (field.type === 'tags') {
    return { value: raw.split(/[,\n]/).map((item) => item.trim()).filter(Boolean) }
  }
  if (field.type === 'scalar') {
    // Marca: verdadeiro/falso, número ou texto, como o motor compara.
    const word = raw.trim()
    if (!word) return { value: undefined }
    if (/^(true|verdadeiro)$/i.test(word)) return { value: true }
    if (/^(false|falso)$/i.test(word)) return { value: false }
    if (/^-?\d+([.,]\d+)?$/.test(word)) return { value: Number(word.replace(',', '.')) }
    return { value: field.max_chars ? word.slice(0, field.max_chars) : word }
  }
  if (field.type === 'json') {
    if (!raw.trim()) return { value: undefined }
    try {
      return { value: JSON.parse(raw) }
    } catch (err) {
      return { error: `JSON inválido: ${err.message}` }
    }
  }
  return { value: field.max_chars ? raw.slice(0, field.max_chars) : raw }
}

/** Escolhas de um campo que aponta para outra seção (ex.: a facção do comerciante). */
export function refOptions(config, ref, current) {
  const options = rowsOf(config, ref)
    .filter((row) => row && typeof row === 'object' && (row.id || row.name))
    .map((row) => ({ value: row.id || row.name, label: row.name || row.title || row.id }))
  if (current && !options.some((option) => option.value === current)) options.push({ value: current, label: current })
  return options
}

// --- linhas com tipo, referências múltiplas e valores iniciais ----------------
// Condições e efeitos de gatilho: cada linha escolhe uma variante (o fato, o
// tipo de efeito) e os campos são os dela. As variantes vêm do esquema.

/** Rótulo de uma escolha: o que o esquema traduziu, senão o próprio valor. */
export function optionLabel(field, option) {
  const named = field && field.option_labels ? field.option_labels[option] : undefined
  return named ?? (option || 'nenhum')
}

/** Valor com que um campo nasce quando a linha ou o objeto dele é criado. */
export function blankValue(field) {
  if (field.type === 'number') return 0
  if (field.type === 'bool') return field.default === true
  if (field.type === 'rows' || field.type === 'refs' || field.type === 'tags') return []
  return ''
}

/** Objeto novo com todos os campos de `field.fields` (ex.: a recompensa de uma missão). */
export function blankObject(field) {
  return Object.fromEntries(((field && field.fields) || []).map((sub) => [sub.key, blankValue(sub)]))
}

/** Variante de uma linha: a que ela diz, senão a padrão do esquema, senão a primeira. */
export function variantOf(field, row) {
  const said = row && typeof row === 'object' ? row[field.variant_key] : undefined
  if (typeof said === 'string' && said) return said
  return field.default_variant || ((field.variants || [])[0] || {}).value || ''
}

/**
 * Campos de uma linha de `rows`: os da variante escolhida (ou `field.fields`
 * numa lista simples) e, por último, as chaves que a linha já tem e o esquema
 * não conhece, para nada ficar escondido.
 */
export function rowSubFields(field, row) {
  const variant = field.variants ? field.variants.find((item) => item.value === variantOf(field, row)) : null
  const fields = [...((field.variants ? variant && variant.fields : field.fields) || [])]
  if (!field.variants) return fields
  const known = new Set([field.variant_key, ...fields.map((sub) => sub.key)])
  for (const [key, value] of Object.entries(row && typeof row === 'object' ? row : {})) {
    if (!known.has(key)) fields.push({ key, type: inferType(value), extra: true })
  }
  return fields
}

function fits(sub, value) {
  if (sub.options) return sub.options.includes(value)
  if (sub.type === 'number') return typeof value === 'number'
  if (sub.type === 'bool') return typeof value === 'boolean'
  if (sub.type === 'rows' || sub.type === 'refs' || sub.type === 'tags') return Array.isArray(value)
  if (sub.type === 'scalar') return ['string', 'number', 'boolean'].includes(typeof value)
  return typeof value === 'string'
}

/** Troca a variante da linha. Fica só o que o tipo novo também aceita (nome, valor, comparação…). */
export function switchVariant(field, row, value) {
  const target = (field.variants || []).find((item) => item.value === value)
  const next = { [field.variant_key]: value }
  for (const sub of (target && target.fields) || []) {
    const before = row && typeof row === 'object' ? row[sub.key] : undefined
    if (before !== undefined && fits(sub, before)) next[sub.key] = before
  }
  return next
}

/** Linha nova no fim de um campo `rows`. Devolve as linhas, ou as mesmas se o campo está cheio. */
export function addSubRow(field, rows) {
  const list = Array.isArray(rows) ? rows : []
  if (field.max_rows && list.length >= field.max_rows) return list
  const first = (field.variants || [])[0]
  return [...list, field.variants && first ? { [field.variant_key]: first.value } : {}]
}

/**
 * Escolhas de um campo `refs` (ex.: missões que esta exige). `exclude` é a
 * própria linha. Um id marcado que não existe mais continua na lista, para
 * poder ser desmarcado.
 */
export function refsOptions(config, ref, selected, exclude = '') {
  const chosen = Array.isArray(selected) ? selected.filter((item) => typeof item === 'string') : []
  const options = refOptions(config, ref).filter((option) => option.value !== exclude)
    .map((option) => ({ ...option, checked: chosen.includes(option.value), missing: false }))
  for (const value of chosen) {
    if (!options.some((option) => option.value === value)) {
      options.push({ value, label: value, checked: true, missing: true })
    }
  }
  return options
}

/** Marca ou desmarca uma referência. Com a lista cheia (`max`), marcar não muda nada. */
export function toggleRef(selected, value, max = 0) {
  const chosen = Array.isArray(selected) ? selected : []
  if (chosen.includes(value)) return chosen.filter((item) => item !== value)
  if (max && chosen.length >= max) return chosen
  return [...chosen, value]
}

/** Texto e tom do indicador de salvamento. */
export function saveLabel({ dirty, saving, error }) {
  if (saving) return { text: 'salvando…', tone: 'busy' }
  if (error) return { text: `não salvou: ${error}`, tone: 'danger' }
  if (dirty) return { text: 'alterações não salvas', tone: 'warn' }
  return { text: 'salvo', tone: 'ok' }
}

/**
 * O que o salvamento automático faz agora. Só entra quando uma edição visual o
 * ligou (`armed`, ver `armsAutosave`): colar um JSON ou carregar o exemplo não
 * grava nada sem o autor mandar. `blocked`: outra aba salvou antes (412) e nada
 * sai daqui até recarregar.
 */
export function autosaveStep({ dirty, armed, saving, canSave, blocked = false }) {
  if (!canSave || !dirty || blocked) return 'idle'
  if (saving) return 'wait'
  return armed ? 'save' : 'manual'
}

/** O servidor ainda não tem mundo gravado para este cenário (`saved` é o JSON gravado). */
export function neverSaved(saved) {
  return typeof saved === 'string' && ['', '{}', 'null'].includes(saved.trim())
}

/**
 * Uma edição visual liga o salvamento automático? Sim quando parte do que está
 * gravado, ou depois de um erro (o autor está corrigindo). Sobre um rascunho que
 * já difere do gravado (exemplo carregado, JSON colado) só liga se o mundo nunca
 * foi salvo: aí não há nada gravado para atropelar, e o ETag do mundo vazio
 * recusa o envio se outra aba salvou primeiro.
 */
export function armsAutosave({ dirty, saveError, saved }) {
  return !dirty || Boolean(saveError) || neverSaved(saved)
}

/** Põe um registro no começo dos recentes, sem repetir. */
export function touchRecent(recents, entry, max = 6) {
  const same = (item) => item.section === entry.section && (item.name || '') === (entry.name || '')
  return [entry, ...(Array.isArray(recents) ? recents : []).filter((item) => item && !same(item))].slice(0, max)
}

/** Renomear uma linha não a tira dos recentes. */
export function renameRecent(recents, section, from, to) {
  return (Array.isArray(recents) ? recents : []).map((item) => (
    item.section === section && item.name === from ? { ...item, name: to } : item
  ))
}

/** Recentes que ainda existem no mundo, com o rótulo e a posição de agora. */
export function resolveRecents(recents, config, schema) {
  const sections = new Map(((schema && schema.sections) || []).map((section) => [section.key, section]))
  const out = []
  for (const item of Array.isArray(recents) ? recents : []) {
    const section = item && sections.get(item.section)
    if (!section) continue
    if (section.kind !== 'list') {
      out.push({ section: section.key, index: -1, label: section.label || section.key })
      continue
    }
    const index = rowsOf(config, section.key).findIndex((row, i) => rowTitle(section, row, i) === item.name)
    if (index >= 0) out.push({ section: section.key, index, label: `${section.label || section.key} › ${item.name}` })
  }
  return out
}
