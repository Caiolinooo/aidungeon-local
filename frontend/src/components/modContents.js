/** "17 gatilhos", "153 nomes trocados"… só o que o mod de fato traz. */
export function contentChips(contents) {
  const c = contents || {}
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`
  return [
    c.triggers ? plural(c.triggers, 'gatilho', 'gatilhos') : '',
    c.instructions ? 'instruções ao narrador' : '',
    c.replacements ? plural(c.replacements, 'nome ou frase trocada', 'nomes e frases trocados') : '',
    c.cards ? plural(c.cards, 'card', 'cards') : '',
    c.patches ? plural(c.patches, 'alteração', 'alterações') : '',
    c.removals ? plural(c.removals, 'remoção', 'remoções') : '',
    c.ai_tasks ? plural(c.ai_tasks, 'instrução por tarefa da IA', 'instruções por tarefa da IA') : '',
    c.scripts ? 'scripts' : '',
  ].filter(Boolean)
}

const FIELD_NAMES = {
  title: 'título', type: 'tipo', triggers: 'gatilhos', entry: 'texto', pinned: 'fixado',
  ai_instructions: 'instruções à IA', plot_essentials: 'essencial da trama', authors_note: 'nota do autor',
  input_modifier: 'script de entrada', context_modifier: 'script de contexto', output_modifier: 'script de saída',
}

/** Nome de cada tarefa da IA que um mundo ou mod pode orientar. */
export const TASK_NAMES = {
  story: 'narração', action_info: 'julgar a ação', npc_intents: 'intenções dos NPCs',
  npc_updates: 'mudanças nos NPCs', new_npc: 'NPC novo', dialogue: 'conversa com NPC', summary: 'resumo',
  location: 'local novo', encounter: 'encontros', item: 'itens',
  'image.npc': 'imagem de NPC', 'image.location': 'imagem de local', 'image.area': 'imagem de área',
  'image.region': 'imagem de região', 'image.item': 'imagem de item',
}

/** Nome das seções de ajustes do mundo que um mod altera por chave ou por inteiro. */
export const SETTING_NAMES = {
  narrator: 'narrador', summary_focus: 'foco do resumo', ask_narrator_prompt: 'pergunta ao narrador',
  quest_guidance: 'orientação das missões', climate: 'clima', scarcity: 'fartura', default_mode: 'modo inicial',
  start_view: 'visão inicial', death: 'morte', end_game: 'fim de jogo', level_progression: 'progressão de nível',
  item_settings: 'ajustes de itens', location_settings: 'ajustes de locais', character_creation: 'criação de personagem',
  power_learning: 'aprendizado de poderes', attribute_names: 'nomes dos atributos', survival: 'sobrevivência',
  life: 'vida dos NPCs', skill_settings: 'perícias', combat: 'combate', success_levels: 'faixas de resultado',
  music: 'trilha',
}

/** "morte" para a seção inteira, "morte: respawn.local" para uma chave dela. */
function settingLabel(row) {
  const name = SETTING_NAMES[row.section] || row.section || row.label
  return row.path ? `${name}: ${row.path}` : name
}

function shown(value) {
  if (value === true) return 'sim'
  if (value === false) return 'não'
  if (value === null || value === undefined || value === '') return 'vazio'
  if (Array.isArray(value)) return value.join(', ') || 'vazio'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/**
 * Prévia de um mod em blocos prontos para a tela:
 * [{key, title, tone: 'add'|'change'|'remove'|'warn', lines: [texto]}].
 * Bloco sem linha não entra; prévia sem efeito devolve [].
 */
export function previewSections(preview) {
  if (!preview) return []
  const adds = preview.adds || {}
  const many = (n, one, plural) => `${n} ${n === 1 ? one : plural}`
  const added = [
    ...(adds.cards || []).map((title) => `Card novo: ${title}`),
    adds.links ? many(adds.links, 'rota nova no mapa', 'rotas novas no mapa') : '',
    (adds.triggers || []).length ? `${many(adds.triggers.length, 'gatilho', 'gatilhos')}: ${adds.triggers.slice(0, 8).join(', ')}${adds.triggers.length > 8 ? '…' : ''}` : '',
    (adds.replacements || []).length ? `Troca de nomes: ${adds.replacements.slice(0, 8).join(', ')}${adds.replacements.length > 8 ? '…' : ''}` : '',
    ...(adds.instructions || []).map((field) => `Muda ${FIELD_NAMES[field] || field}`),
    ...(adds.scripts || []).map((hook) => `Muda ${FIELD_NAMES[hook] || hook}`),
    (adds.ai_tasks || []).length ? `Orienta a IA em: ${adds.ai_tasks.map((task) => TASK_NAMES[task] || task).join(', ')}` : '',
  ].filter(Boolean)
  const changed = (preview.changes || []).flatMap((row) => (row.fields || []).map((field) => (
    // Ajuste do mundo: o campo é o caminho da chave; texto inteiro vem como "text".
    row.kind === 'world_setting'
      ? `${settingLabel(row)} · ${field.field === 'text' ? 'texto' : field.field}: ${shown(field.before)} → ${shown(field.after)}`
      : `${row.label} · ${FIELD_NAMES[field.field] || field.field}: ${shown(field.before)} → ${shown(field.after)}`)))
  const removed = (preview.removes || []).map((row) => {
    if (row.kind === 'world_setting') return `Ajuste do mundo: ${settingLabel(row)}`
    return row.kind === 'card' ? `Card: ${row.label}` : row.label
  })
  const dangling = (preview.dangling || []).map((row) => `${row.label}: ${row.reason}`)
  const limits = (preview.limits || []).map((row) => `${row.what}: ${row.count} (máximo ${row.max})`)
  return [
    { key: 'adds', title: 'Entra', tone: 'add', lines: added },
    { key: 'changes', title: 'Muda', tone: 'change', lines: changed },
    { key: 'removes', title: 'Sai', tone: 'remove', lines: removed },
    { key: 'dangling', title: 'Fica sem destino', tone: 'warn', lines: dangling },
    { key: 'limits', title: 'Passa do limite', tone: 'warn', lines: limits },
  ].filter((section) => section.lines.length)
}

/** Título curto da prévia: instalar ou trocar de versão. */
export function previewTitle(preview) {
  if (!preview?.mod) return ''
  const name = `${preview.mod.title} v${preview.mod.version}`
  if (preview.already_applied) return `${name} já está aplicado`
  return preview.replaces ? `${name} (troca a v${preview.replaces.version})` : name
}

/** A lista de ids com o item de `index` movido uma posição; a mesma lista se não dá. */
export function movedOrder(ids, index, delta) {
  const to = index + delta
  if (index < 0 || index >= ids.length || to < 0 || to >= ids.length) return ids
  const out = ids.slice()
  const [item] = out.splice(index, 1)
  out.splice(to, 0, item)
  return out
}
