// Fila de mídia do cenário no editor: lê a fila enquanto houver pedido ativo e
// devolve a imagem pronta para a ficha do formulário (`onImage(título, id)`).
import { useCallback, useEffect, useRef, useState } from 'react'
import { cancelScenarioMediaJob, listScenarioMediaJobs, requestCardMedia } from '../api/media.js'
import { getWorldVoices } from '../api/soundtrack.js'
import { hasActive, mediaErrorText, newlyDone } from './scenarioMediaView.js'

export function useScenarioMedia(scenarioId, { onImage, toast, rev = 0 } = {}) {
  const [jobs, setJobs] = useState([])
  // Elenco de vozes declarado no JSON de mundo (`rev` muda quando ele é salvo).
  const [cast, setCast] = useState({ voices: [], tag_groups: {} })
  const jobsRef = useRef([])
  const onImageRef = useRef(onImage)
  onImageRef.current = onImage

  const accept = useCallback((next) => {
    for (const job of newlyDone(jobsRef.current, next)) {
      onImageRef.current?.(job.payload?.title || '', job.result.image.id)
    }
    jobsRef.current = next
    setJobs(next)
  }, [])

  const reload = useCallback(async () => {
    if (!scenarioId) return
    try {
      accept((await listScenarioMediaJobs(scenarioId)).jobs || [])
    } catch {
      /* a fila é acessória: o editor continua */
    }
  }, [scenarioId, accept])

  useEffect(() => {
    jobsRef.current = []
    setJobs([])
    reload()
  }, [scenarioId, reload])

  useEffect(() => {
    if (!scenarioId) {
      setCast({ voices: [], tag_groups: {} })
      return undefined
    }
    let alive = true
    getWorldVoices('scenario', scenarioId)
      .then((data) => { if (alive) setCast({ voices: data.voices || [], tag_groups: data.tag_groups || {} }) })
      .catch(() => { /* sem elenco: as fichas seguem sem voz do mundo */ })
    return () => {
      alive = false
    }
  }, [scenarioId, rev])

  const active = hasActive(jobs)
  useEffect(() => {
    if (!scenarioId || !active) return undefined
    const timer = setInterval(reload, 3000)
    return () => clearInterval(timer)
  }, [scenarioId, active, reload])

  const request = useCallback(async (card, payload) => {
    try {
      const result = await requestCardMedia(scenarioId, {
        title: card.title || '', cardType: card.type || '', entry: card.entry || '',
        prompt: card.portrait_prompt || '', ...payload,
      })
      if (result.status === 'ready') onImageRef.current?.(card.title || '', result.image.id)
      await reload()
      return result
    } catch (error) {
      toast?.(mediaErrorText(error))
      return null
    }
  }, [scenarioId, reload, toast])

  const cancel = useCallback(async (jobId) => {
    try {
      await cancelScenarioMediaJob(scenarioId, jobId)
    } catch (error) {
      toast?.(error.message)
    }
    reload()
  }, [scenarioId, reload, toast])

  return { scenarioId, jobs, request, cancel, voices: cast.voices, voiceGroups: cast.tag_groups }
}
