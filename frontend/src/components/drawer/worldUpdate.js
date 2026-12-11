function names(rows) {
  // "Itens: Amuleto, Lanterna" por seção; seção sem nome de linha entra sozinha.
  const groups = new Map()
  for (const row of Array.isArray(rows) ? rows : []) {
    const label = row.label || row.section || ''
    if (!groups.has(label)) groups.set(label, [])
    if (row.name) groups.get(label).push(row.name)
  }
  return [...groups.entries()].map(([label, list]) => (list.length ? `${label}: ${list.join(', ')}` : label))
}

/**
 * Texto do cartão "versão nova do mundo" a partir da prévia do servidor:
 * null quando não há o que atualizar; senão
 * { title, button, groups: [{ key, title, lines }], keeps }.
 */
export function updateView(preview) {
  if (!preview || !preview.available || !preview.source) return null
  const version = preview.source.version
  const groups = [
    { key: 'added', title: 'Entra', lines: names(preview.added) },
    { key: 'changed', title: 'Muda', lines: names(preview.changed) },
    { key: 'removed', title: 'Sai', lines: names(preview.removed) },
  ].filter((group) => group.lines.length > 0)
  return {
    title: version
      ? `Versão ${version} do mundo disponível${preview.source.current_version ? ` (este save está na ${preview.source.current_version})` : ''}`
      : 'O mundo de origem mudou desde que este save começou',
    button: version ? `Atualizar para a versão ${version}` : 'Atualizar para o mundo atual',
    groups,
    keeps: Array.isArray(preview.keeps) ? preview.keeps : [],
  }
}
