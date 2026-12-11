// Retrato próprio e retratos anteriores do personagem (ficha do jogador).

export const PORTRAIT_TYPES = ['image/jpeg', 'image/png', 'image/webp']
export const PORTRAIT_MAX_BYTES = 8 * 1024 * 1024

/** Mensagem de erro para um arquivo que o backend recusaria, ou '' se serve. */
export function portraitFileError(file) {
  if (!file) return 'Escolha uma imagem.'
  if (!PORTRAIT_TYPES.includes(String(file.type || '').toLowerCase())) return 'Envie uma imagem JPEG, PNG ou WebP.'
  if (Number(file.size) > PORTRAIT_MAX_BYTES) return 'A imagem passa de 8 MB.'
  if (!Number(file.size)) return 'O arquivo está vazio.'
  return ''
}

/** Anteriores sem o atual e sem repetição, o mais recente primeiro. */
export function previousPortraits(view) {
  const current = view?.current?.id || ''
  const seen = new Set()
  return (Array.isArray(view?.history) ? view.history : []).filter((item) => {
    if (!item?.id || item.id === current || seen.has(item.id)) return false
    seen.add(item.id)
    return true
  })
}

export function portraitOrigin(item) {
  if (!item) return ''
  return item.own ? 'Enviado por você' : 'Gerado pelo jogo'
}
