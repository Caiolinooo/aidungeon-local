// Textos do painel "Histórico" do editor do mundo.

const SECTIONS = {
  story_cards: 'Fichas',
  story_starts: 'Inícios',
  'world.quests': 'Missões',
  'world.triggers': 'Gatilhos',
  'world.items': 'Itens',
  'world.factions': 'Facções',
  'world.game_modes': 'Modos de jogo',
  'world.traits': 'Traços',
  'world.powers': 'Habilidades',
  'world.arcs': 'Arcos',
  'world.events': 'Eventos',
  'world.premade_characters': 'Personagens prontos',
  'world.narrator': 'Estilo do narrador',
  'world.map': 'Mapa',
}
const FIELDS = {
  title: 'título', description: 'descrição', ai_instructions: 'instruções de IA',
  plot_essentials: 'pano de fundo', authors_note: 'nota do autor', image_style: 'estilo de imagem',
  tags: 'tags', third_person: 'narração em terceira pessoa',
}

export function revisionLabel(revision) {
  if (!revision) return ''
  const when = new Date(revision.created_at)
  const date = Number.isNaN(when.getTime()) ? revision.created_at
    : when.toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' })
  const who = revision.author ? ` · ${revision.author}` : ''
  return `#${revision.seq} · ${date}${who}${revision.restored_from ? ' · restaurada' : ''}`
}

function names(list, total) {
  const shown = (list || []).slice(0, 4).join(', ')
  return total > 4 ? `${shown} e mais ${total - 4}` : shown
}

// Diferença entre duas revisões -> frases curtas.
export function diffLines(diff) {
  if (!diff) return []
  if (diff.same) return ['Nada mudou.']
  const lines = []
  if (diff.fields?.length) lines.push('Mudou: ' + diff.fields.map(key => FIELDS[key] || key).join(', ') + '.')
  for (const [key, change] of Object.entries(diff.sections || {})) {
    const label = SECTIONS[key] || key.replace(/^world\./, '')
    const counts = change?.counts || {}
    const parts = []
    if (counts.added) parts.push(change.added?.length ? `novos: ${names(change.added, counts.added)}` : 'adicionado')
    if (counts.changed) parts.push(change.changed?.length ? `alterados: ${names(change.changed, counts.changed)}` : 'alterado')
    if (counts.removed) parts.push(change.removed?.length ? `removidos: ${names(change.removed, counts.removed)}` : 'removido')
    lines.push(`${label}: ${parts.join('; ') || 'alterado'}.`)
  }
  return lines
}

// O servidor recusou o save porque outra pessoa (ou outra aba) salvou antes.
export function isSaveConflict(error) {
  return error?.status === 412 || error?.code === 'world_conflict'
}

export const CONFLICT_TEXT = 'Alguém salvou antes de você. Copie o que quiser manter e recarregue para ver a versão atual.'
