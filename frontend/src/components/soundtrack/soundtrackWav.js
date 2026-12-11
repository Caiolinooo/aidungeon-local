// Tema embutido como arquivo WAV (PCM 16 bits, mono), montado no navegador.

import { renderTheme, themeById } from './soundtrackMusic.js'

export function wavFromSamples(samples, sampleRate) {
  const count = samples.length
  const bytes = new Uint8Array(44 + count * 2)
  const view = new DataView(bytes.buffer)
  const text = (offset, value) => {
    for (let i = 0; i < value.length; i += 1) view.setUint8(offset + i, value.charCodeAt(i))
  }
  text(0, 'RIFF')
  view.setUint32(4, 36 + count * 2, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  view.setUint32(16, 16, true) // tamanho do bloco fmt
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // mono
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true) // bytes por segundo
  view.setUint16(32, 2, true) // bytes por amostra
  view.setUint16(34, 16, true)
  text(36, 'data')
  view.setUint32(40, count * 2, true)
  for (let i = 0; i < count; i += 1) {
    const value = Math.max(-1, Math.min(1, Number(samples[i]) || 0))
    view.setInt16(44 + i * 2, Math.round(value < 0 ? value * 32768 : value * 32767), true)
  }
  return bytes
}

export function themeWav(themeId) {
  const theme = themeById(themeId)
  if (!theme) throw new Error('Tema desconhecido.')
  const rendered = renderTheme(theme.id)
  return { name: `${fileSafe(theme.title)}.wav`, bytes: wavFromSamples(rendered.samples, rendered.sampleRate) }
}

export function fileSafe(name) {
  const clean = String(name || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
    .replace(/[^A-Za-z0-9 _-]+/g, '').trim().replace(/\s+/g, '-')
  return clean || 'faixa'
}

// Entrega um Blob ao jogador como download.
export function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}
