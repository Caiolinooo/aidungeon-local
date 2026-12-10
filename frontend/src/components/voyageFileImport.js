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
  item_settings: 'Espaços de equipamento',
  death: 'Regras de morte',
  narrator: 'Estilo do narrador',
  character_creation: 'Criação de personagem',
  plot_essentials: 'Pano de fundo',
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
