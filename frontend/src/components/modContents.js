/** "17 gatilhos", "153 nomes trocados"… só o que o mod de fato traz. */
export function contentChips(contents) {
  const c = contents || {}
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`
  return [
    c.triggers ? plural(c.triggers, 'gatilho', 'gatilhos') : '',
    c.instructions ? 'instruções ao narrador' : '',
    c.replacements ? plural(c.replacements, 'nome ou frase trocada', 'nomes e frases trocados') : '',
    c.cards ? plural(c.cards, 'card', 'cards') : '',
    c.scripts ? 'scripts' : '',
  ].filter(Boolean)
}
