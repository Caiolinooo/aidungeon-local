// Textos do botão de arte de item, a partir da resposta de
// POST /adventures/{id}/sim/items/{nome}/image.

const ERRORS = {
  image_disabled: 'A geração de imagens está desligada nas Configurações.',
  image_too_large: 'A imagem passa de 8 MB.',
  invalid_image: 'Envie uma imagem JPEG, PNG ou WebP.',
}

export function itemImageMessage(result, name) {
  if (result?.error) {
    return ERRORS[result.error.code] || result.error.message || 'Não foi possível mudar a arte do item.'
  }
  if (result?.status === 'pending') return `Pintando a arte de ${name}. Ela aparece aqui quando ficar pronta.`
  if (result?.status === 'ready') return `Arte de ${name} atualizada.`
  return ''
}

// Enquanto a arte gerada não chega, vale perguntar de novo ao servidor.
export function shouldPoll(result) {
  return result?.status === 'pending'
}
