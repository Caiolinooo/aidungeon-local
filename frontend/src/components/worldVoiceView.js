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

// mode 'voice': a ficha guarda a voz do servidor (aventura em jogo); duas
// vozes do mundo podem usar a mesma, e `linkedId` (world_voice_id da ficha)
// diz qual delas é. mode 'id': a ficha guarda o id da voz do mundo (editor).
export function isChosen(voice, value, mode = 'voice', linkedId = '') {
  if (!value) return false
  if (mode === 'id') return voice.id === value
  return voice.voice === value && (!linkedId || voice.id === linkedId)
}

// A ligação da ficha só vale enquanto ela usa a voz do servidor daquela voz
// do mundo: trocada à mão, a ligação caiu.
export function linkedVoiceId(voices, value, voiceId) {
  if (!value || !voiceId) return ''
  return (voices || []).some((voice) => voice.id === voiceId && voice.voice === value) ? voiceId : ''
}

// Velocidade da fala de uma ficha, igual ao servidor (world_voices.card_speed):
// a da voz do mundo ligada; sem ligação, a da única voz do mundo que usa
// aquela voz do servidor; com duas ou mais, 1.
export function voiceSpeed(voices, value, voiceId = '') {
  if (!value) return 1
  const list = voices || []
  const linked = list.find((voice) => voice.id === voiceId && voice.voice === value)
  if (linked) return Number(linked.speed) || 1
  const same = list.filter((voice) => voice.voice === value)
  return same.length === 1 ? Number(same[0].speed) || 1 : 1
}

export function chosenVoice(voices, value, mode = 'voice', linkedId = '') {
  return (voices || []).find((voice) => isChosen(voice, value, mode, linkedId)) || null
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
