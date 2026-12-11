// Pacote do cenário (.zip com mídia) e duplicação: textos do que entrou e do que ficou de fora.
// Formato e regras: backend/app/scenario_package.py.

const REASON = {
  private_identity: 'pessoa real ou identidade privada',
  foreign_owner: 'clone de voz de outra conta',
  media_off: 'mídia desligada ao baixar',
  voices_off: 'vozes desligadas ao baixar',
  missing: 'não existia mais',
  missing_file: 'arquivo não estava no disco',
}
const KIND = { image: 'Imagem', cover: 'Capa', track: 'Faixa', voice: 'Voz' }

export const PACKAGE_TEXT = 'O pacote é um arquivo .zip com fichas, inícios, o mundo e o arquivo de origem '
  + '(se o cenário foi importado), mais as imagens das fichas, a capa, a trilha e as suas vozes clonadas. '
  + 'Imagem e voz de ficha marcada como pessoa real ficam de fora. '
  + 'Importar um pacote cria um cenário novo; nada é sobrescrito.'

/** `.zip` é o pacote com mídia; o resto é tratado como o pacote JSON antigo. */
export function isZipPackage(file) {
  const name = String(file?.name || '').toLowerCase()
  return name.endsWith('.zip') || file?.type === 'application/zip' || file?.type === 'application/x-zip-compressed'
}

function plural(n, one, many) {
  return `${n} ${n === 1 ? one : many}`
}

/** "2 imagens, capa, 1 faixa" — o que veio junto com o cenário. */
export function mediaLine(report) {
  const counts = report?.counts || {}
  const parts = []
  if (counts.images) parts.push(plural(counts.images, 'imagem', 'imagens'))
  if (counts.cover) parts.push('capa')
  if (counts.tracks) parts.push(plural(counts.tracks, 'faixa', 'faixas'))
  if (counts.voices) parts.push(plural(counts.voices, 'voz', 'vozes'))
  return parts.join(', ')
}

/** Avisos do servidor mais uma linha por item que ficou de fora. */
export function packageWarnings(report) {
  const omitted = (report?.omitted || []).map((row) => {
    const who = row.card || row.name
    return `${KIND[row.kind] || row.kind}${who ? ` (${who})` : ''} ficou de fora: ${REASON[row.reason] || row.reason}.`
  })
  return [...(report?.warnings || []), ...omitted]
}

export function importedNote(report) {
  const media = mediaLine(report)
  return `"${report?.title || 'Cenário'}" foi criado` + (media ? ` com ${media}.` : '.')
}

export function duplicatedNote(report) {
  const left = packageWarnings(report).length
  return 'Cenário duplicado.' + (left ? ` ${plural(left, 'item ficou', 'itens ficaram')} de fora da cópia.` : '')
}
