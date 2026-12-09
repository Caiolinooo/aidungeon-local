// O endpoint de referências recebe imagens. Só o quadro decodificado sai do navegador.
export async function firstVideoFrame(file) {
  const video = document.createElement('video')
  const url = URL.createObjectURL(file)
  video.muted = true
  video.playsInline = true
  video.preload = 'auto'
  let timer
  try {
    await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('O vídeo demorou para carregar. Tente outro arquivo ou uma foto.')), 20000)
      video.onerror = () => reject(new Error('O navegador não conseguiu abrir o vídeo. Tente outro formato ou uma foto.'))
      video.onloadedmetadata = () => {
        if (!video.videoWidth || !video.videoHeight) reject(new Error('O arquivo não tem uma faixa de vídeo com imagem.'))
      }
      video.onloadeddata = resolve
      video.src = url
    })
    const { videoWidth, videoHeight } = video
    if (!videoWidth || !videoHeight) throw new Error('O arquivo não tem uma faixa de vídeo com imagem.')
    const scale = Math.min(1, 1600 / Math.max(videoWidth, videoHeight))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(videoWidth * scale))
    canvas.height = Math.max(1, Math.round(videoHeight * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('O navegador não conseguiu extrair a imagem do vídeo.')
    context.drawImage(video, 0, 0, canvas.width, canvas.height)
    const jpeg = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.9))
    if (!jpeg?.size || jpeg.type !== 'image/jpeg') throw new Error('Não foi possível converter o quadro em JPEG.')
    return new File([jpeg], 'quadro-de-referencia.jpg', { type: 'image/jpeg' })
  } finally {
    clearTimeout(timer)
    video.onerror = video.onloadedmetadata = video.onloadeddata = null
    video.removeAttribute('src')
    video.load()
    URL.revokeObjectURL(url)
  }
}
