// Fila de mídia do cenário no editor: lê a fila enquanto houver pedido ativo e
// devolve a imagem pronta para a ficha do formulário (`onImage(título, id)`).
import { useCallback, useEffect, useRef, useState } from 'react'
import { cancelScenarioMediaJob, listScenarioMediaJobs, requestCardMedia } from '../api/media.js'
import { hasActive, mediaErrorText, newlyDone } from './scenarioMediaView.js'

export function useScenarioMedia(scenarioId, { onImage, toast } = {}) {
  const [jobs, setJobs] = useState([])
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

  return { scenarioId, jobs, request, cancel }
}
