// Vozes do mundo: etiquetas (gênero, idade, tom) como filtro onde se escolhe
// a voz. Só lógica, testada em frontend/tests/worldVoiceView.test.js.

export const GROUP_LABEL = { genero: 'Gênero', idade: 'Idade', tom: 'Tom', outras: 'Outras' }

// Etiquetas que existem nas vozes, separadas pelos grupos conhecidos; o que
// o autor inventou cai em "outras". Grupo vazio não aparece.
export function tagGroups(voices, groups = {}) {
  const present = new Set()
  for (const voice of voices || []) for (const tag of voice.tags || []) present.add(tag)
  const known = new Set()
  const rows = []
  for (const id of ['genero', 'idade', 'tom']) {
    const tags = (groups[id] || []).filter((tag) => present.has(tag))
    for (const tag of tags) known.add(tag)
    if (tags.length) rows.push({ id, label: GROUP_LABEL[id], tags })
  }
  const others = [...present].filter((tag) => !known.has(tag)).sort((a, b) => a.localeCompare(b, 'pt-BR'))
  if (others.length) rows.push({ id: 'outras', label: GROUP_LABEL.outras, tags: others })
  return rows
}

export function toggleTag(selected, tag) {
  const list = selected || []
  return list.includes(tag) ? list.filter((item) => item !== tag) : [...list, tag]
}

// Voz que tem todas as etiquetas marcadas.
export function filterVoices(voices, selected) {
  const wanted = selected || []
  return (voices || []).filter((voice) => wanted.every((tag) => (voice.tags || []).includes(tag)))
}

// mode 'voice': a ficha guarda a voz do servidor (aventura em jogo).
// mode 'id': a ficha guarda o id da voz do mundo (editor de cenário).
export function isChosen(voice, value, mode = 'voice') {
  if (!value) return false
  return mode === 'id' ? voice.id === value : voice.voice === value
}

export function chosenVoice(voices, value, mode = 'voice') {
  return (voices || []).find((voice) => isChosen(voice, value, mode)) || null
}

export function voiceTitle(voice) {
  const bits = [voice.voice]
  if (voice.speed && voice.speed !== 1) bits.push(`${String(voice.speed).replace('.', ',')}×`)
  if ((voice.tags || []).length) bits.push(voice.tags.join(', '))
  return bits.join(' · ')
}

export function emptyFilterText(selected) {
  return `Nenhuma voz do mundo é ${(selected || []).join(' + ')}.`
}
