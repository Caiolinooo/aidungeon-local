// Leitura local do JSON de mundo do Voyage e rótulos do relatório de importação.

export const MAX_FILE_BYTES = 16 * 1024 * 1024

const LABELS = {
  'story_cards.character': 'Personagens (NPCs)',
  'story_cards.location': 'Locais (com áreas)',
  'story_cards.other': 'Lore do mundo',
  'story_cards.skill': 'Perícias',
  story_starts: 'Inícios',
  quests: 'Missões',
  triggers: 'Gatilhos',
  items: 'Itens',
  premade_characters: 'Personagens prontos',
  factions: 'Facções',
  game_modes: 'Modos de jogo',
  traits: 'Traços',
  trait_categories: 'Categorias de traço',
  powers: 'Habilidades',
  regions: 'Regiões',
  realms: 'Reinos',
  npc_types: 'Tipos de NPC',
  resources: 'Recursos',
  arcs: 'Arcos',
  events: 'Eventos',
  encounters: 'Encontros',
  voices: 'Vozes',
  item_settings: 'Itens: espaços, moeda e itens iniciais',
  death: 'Regras de morte',
  narrator: 'Estilo do narrador',
  character_creation: 'Criação de personagem',
  success_levels: 'Faixas de desfecho',
  relationship_stages: 'Estágios de vínculo',
  skill_settings: 'Perícias: progressão',
  level_progression: 'Níveis',
  end_game: 'Finais',
  location_settings: 'Viagem e encontros',
  attribute_names: 'Nomes dos atributos',
  quest_guidance: 'Orientação de missões',
  replacements: 'Troca de nomes',
  ai_tasks: 'Orientação de IA por tarefa',
  map: 'Mapa: rotas e ponto de partida',
  start_setups: 'Inícios: local, itens, missões e modo',
  random_names: 'Nomes aleatórios',
  archetypes: 'Arquétipos',
  author_seeds: 'Sementes do autor',
  tips: 'Dicas',
  plot_essentials: 'Pano de fundo',
}

// O que a exportação V38 leva e o que não tem lugar no formato.
export const EXPORT_INCLUDES = 'Vai no arquivo: fichas (personagens, locais com áreas e posição, lore), inícios, '
  + 'missões, gatilhos, itens, traços, habilidades, facções, modos de jogo, personagens prontos, regiões, '
  + 'arcos, eventos, vozes, regras do mundo e orientação de IA.'
export const EXPORT_EXCLUDES = 'Ficam de fora: lojas, clima, sobrevivência, vida dos NPCs, fartura, rotas do mapa, '
  + 'mods, LoRAs, regras e flags.'
// Com o bloco de seções próprias ligado, essas seções vão junto, onde só este jogo lê.
export const EXPORT_EXTENSION = 'Lojas, clima, sobrevivência, vida dos NPCs, fartura, rotas do mapa, mods, LoRAs, '
  + 'regras e flags vão num bloco à parte, que só este jogo lê: importar o arquivo aqui traz tudo de volta. '
  + 'Imagens e músicas ficam de fora; para elas, use o pacote do cenário.'

// O texto "vai no arquivo / fica de fora" do botão de exportar, conforme a opção do bloco.
export function exportNote(withExtension) {
  return `${EXPORT_INCLUDES} ${withExtension ? EXPORT_EXTENSION : EXPORT_EXCLUDES}`
}

const EXTENSION_LABELS = {
  shops: 'lojas', climate: 'clima', survival: 'sobrevivência', life: 'vida dos NPCs', scarcity: 'fartura',
  map: 'rotas do mapa', mods: 'mods', image_loras: 'LoRAs', rules: 'regras', flags: 'flags',
  faction_stages: 'estágios de reputação', power_learning: 'poderes aprendidos', summary_focus: 'foco do resumo',
  ask_narrator_prompt: 'perguntar ao narrador', start_view: 'visão inicial', combat: 'ajuste do combate',
  music: 'trilha', _unknown: 'chaves que o motor não conhece',
}

// Uma frase sobre o bloco de seções próprias que foi no arquivo.
export function extensionLine(report) {
  const extension = report?.extension
  if (!extension) return ''
  const names = [...(extension.world || []), ...(extension.mapped || [])]
    .map(key => EXTENSION_LABELS[key] || LABELS[key] || key)
  if (extension.cards) names.push(`${extension.cards} ficha(s)`)
  if (extension.scenario?.length) names.push('instruções do cenário')
  return names.length ? 'No bloco deste jogo: ' + names.join(', ') + '.' : ''
}

// A versão do motor que o arquivo exportado declara.
export function versionLine(report) {
  const version = report?.version
  if (!version?.label) return version ? 'O arquivo não declara a versão do motor (o de origem também não).' : ''
  return `Versão declarada no arquivo: V${version.heroesVersion}`
    + (version.compatibilityRevision != null ? ` revisão ${version.compatibilityRevision}.` : '.')
}

export function parseWorldFile(text, size = text.length) {
  if (size > MAX_FILE_BYTES) return { error: 'Arquivo grande demais (limite de 16 MB).' }
  try {
    const document = JSON.parse(text)
    if (!document || typeof document !== 'object' || Array.isArray(document)) {
      return { error: 'O arquivo precisa ser um objeto JSON.' }
    }
    return { document }
  } catch (err) {
    return { error: 'JSON inválido: ' + err.message }
  }
}

export function preservedRows(report) {
  return Object.entries(report?.preserved || {})
    .filter(([, n]) => n > 0)
    .map(([key, n]) => ({ key, label: LABELS[key] || key, n }))
}

export function skippedRows(report) {
  return Object.entries(report?.skipped || {}).map(([key, n]) => ({ key, label: key, n }))
}

// Uma linha por seção do arquivo: quantos registros havia e quantos entraram.
export function sectionRows(report) {
  return (report?.sections || []).map(row => ({
    key: row.key,
    label: LABELS[row.key] || row.key,
    found: row.found,
    kept: row.kept,
    dropped: row.dropped,
  }))
}

// Gatilhos que ficaram de fora (com o motivo) e os que entraram sem algum efeito.
export function triggerRows(report) {
  const dropped = (report?.dropped_triggers || [])
    .map(row => ({ key: row.id, label: `${row.name || row.id}: ${row.reason}` }))
  const partial = (report?.partial_triggers || [])
    .map(row => ({ key: row.id, label: `${row.name || row.id}: sem ${(row.dropped || []).join(', ')}` }))
  return { dropped, partial }
}

export function sizeLine(report) {
  const size = report?.size
  if (!size?.limit) return ''
  const pct = Math.max(1, Math.round((size.chars / size.limit) * 100))
  return `O mundo ocupa ${pct}% do limite de gravação.`
}

const KINDS = {
  NPC: 'personagem', Location: 'local', WorldLore: 'lore', Skill: 'perícia', Area: 'área', StoryStart: 'início',
  Quest: 'missão', Objective: 'objetivo', TriggerDefinition: 'gatilho', QuestTrigger: 'gatilho',
  ItemDefinition: 'item', Trait: 'traço', Ability: 'habilidade', Faction: 'facção', GameMode: 'modo de jogo',
}

function countKinds(rows) {
  const counts = new Map()
  for (const row of rows || []) {
    const label = KINDS[row.kind] || row.kind
    counts.set(label, (counts.get(label) || 0) + 1)
  }
  return [...counts].map(([label, n]) => `${n} ${label}`).join(', ')
}

// Resumo do relatório de exportação, em frases curtas.
export function exportSummary(report) {
  if (!report) return []
  const lines = []
  if (report.mode === 'overlay') {
    const touched = (report.changed?.length || 0) + (report.added?.length || 0) + (report.removed?.length || 0)
      + (report.sections?.length || 0)
    lines.push(touched
      ? 'Suas edições foram aplicadas sobre o arquivo de origem; o resto saiu igual.'
      : 'Nada foi editado: o arquivo saiu igual ao de origem.')
  } else {
    lines.push('Mundo criado aqui: saiu um documento V38 completo.')
  }
  if (report.changed?.length) lines.push('Alterados: ' + countKinds(report.changed) + '.')
  if (report.added?.length) lines.push('Novos: ' + countKinds(report.added) + '.')
  if (report.removed?.length) lines.push('Removidos: ' + countKinds(report.removed) + '.')
  if (report.not_exported?.length) {
    lines.push('Sem lugar no V38, ficou de fora: ' + report.not_exported.map(key => LABELS[key] || key).join(', ') + '.')
  }
  for (const line of [extensionLine(report), versionLine(report)]) if (line) lines.push(line)
  return [...lines, ...(report.notes || [])]
}

// Nome de arquivo seguro a partir do título.
export function fileSlug(title, fallback = 'mundo') {
  const slug = String(title || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
    .toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60)
  return slug || fallback
}
