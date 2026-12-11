// Lógica pura da conferência por etapa e da lista de chaves de API.

function plural(count, one, many) {
  return count === 1 ? `1 ${one}` : `${count} ${many}`
}

/** Resultado da conferência pronto para a tela. */
export function checkView(result) {
  if (!result) return null
  const errors = result.errors || []
  const warnings = result.warnings || []
  const publish = result.stage === 'publish'
  let headline
  if (errors.length > 0) {
    headline = publish
      ? `${plural(errors.length, 'problema impede', 'problemas impedem')} a publicação.`
      : `${plural(errors.length, 'erro', 'erros')} no rascunho.`
  } else if (publish) {
    headline = warnings.length ? 'Dá para publicar. Veja os avisos.' : 'Pronto para publicar.'
  } else {
    headline = warnings.length ? 'Rascunho sem erros. Veja os avisos.' : 'Rascunho sem erros.'
  }
  return { tone: errors.length ? 'danger' : warnings.length ? 'warn' : 'ok', headline, errors, warnings }
}

function day(iso) {
  const date = iso ? new Date(iso) : null
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString('pt-BR', { timeZone: 'UTC' }) : ''
}

/** Chaves para a lista: ativas primeiro, com o que dá para saber de cada uma. */
export function keyRows(keys) {
  return (Array.isArray(keys) ? keys : [])
    .map((key) => {
      const active = !key.revoked_at
      const parts = [`${key.prefix || 'aidl_'}…`, `criada em ${day(key.created_at)}`]
      if (active) parts.push(key.last_used_at ? `último uso em ${day(key.last_used_at)}` : 'nunca usada')
      else parts.push(`revogada em ${day(key.revoked_at)}`)
      return { id: key.id, title: key.label || 'Chave sem nome', detail: parts.join(' · '), active }
    })
    .sort((a, b) => Number(b.active) - Number(a.active))
}
