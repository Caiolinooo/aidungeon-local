/** Catálogo de publicações. Usa `request` de api.js — não editar api.js.
 *
 * Jogar (owner integra um dos dois, não os dois ao mesmo tempo):
 * - prop `onPlay({ publicationId, version, title })` em Catalog
 * - ou `window.addEventListener(PLAY_PUBLICATION_EVENT, (event) => event.detail)`
 *   detail: `{ publicationId, version, title }`
 * Se `onPlay` existe, o evento não dispara.
 *
 * Remix:
 * - prop `onRemix({ publicationId, version, scenarioId, title, scenario })`
 * - ou `REMIX_PUBLICATION_EVENT` (`aidl:publication-remix`)
 *   detail: `{ publicationId, version, scenarioId, title, scenario }`
 */

import { request } from '../api.js'

export const PLAY_PUBLICATION_EVENT = 'aidl:play-publication'
export const REMIX_PUBLICATION_EVENT = 'aidl:publication-remix'

function query(params) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value != null && value !== '') search.set(key, value)
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

// Filtros: q (aceita "frase exata"), tag, tags (a,b), sort (new|likes|plays|updated),
// author, rating (livre,12,16,18), mods, bookmarked, following, revised, mine.
export function listPublications({
  q, tag, tags, sort, limit, author, rating, mods, bookmarked, following, revised, mine,
} = {}) {
  const flag = (value) => (value ? 'true' : '')
  return request(`/publications${query({
    q, tag, tags, sort, limit, author, rating,
    mods: flag(mods), bookmarked: flag(bookmarked), following: flag(following),
    revised: flag(revised), mine: flag(mine),
  })}`)
}

export function getPublication(id) {
  return request(`/publications/${encodeURIComponent(id)}`)
}

export function getPublicationVersion(id, version) {
  return request(`/publications/${encodeURIComponent(id)}/versions/${version}`)
}

// title/description/tags sobrepõem a origem e entram no snapshot da versão;
// status/visibility/remixable/content_rating/long_description são os
// controles do autor (os mesmos de patchPublication).
export function publishPublication({ kind, source_id, cover_image, ...extra }) {
  const body = { kind, source_id }
  if (cover_image) body.cover_image = cover_image
  for (const key of ['title', 'description', 'tags', 'status', 'visibility', 'remixable',
    'content_rating', 'long_description']) {
    if (extra[key] != null) body[key] = extra[key]
  }
  return request('/publications', { method: 'POST', body })
}

export function patchPublication(id, changes) {
  return request(`/publications/${encodeURIComponent(id)}`, { method: 'PATCH', body: changes })
}

export function setBookmark(id, saved) {
  return request(`/publications/${encodeURIComponent(id)}/bookmark`, {
    method: saved ? 'PUT' : 'DELETE',
  })
}

// { items, summary: {average, count, versions}, can_rate, can_reply, my_adventures }
export function listFeedback(id) {
  return request(`/publications/${encodeURIComponent(id)}/feedback`)
}

export function postFeedback(id, { rating, comment = '', version, adventure_id, turn_seq }) {
  const body = { rating, comment }
  if (version != null) body.version = version
  if (adventure_id) body.adventure_id = adventure_id
  if (turn_seq != null && turn_seq !== '') body.turn_seq = Number(turn_seq)
  return request(`/publications/${encodeURIComponent(id)}/feedback`, { method: 'POST', body })
}

export function replyFeedback(id, feedbackId, text) {
  return request(
    `/publications/${encodeURIComponent(id)}/feedback/${encodeURIComponent(feedbackId)}/reply`,
    { method: 'PUT', body: { text } },
  )
}

export function deleteFeedback(id, feedbackId) {
  return request(
    `/publications/${encodeURIComponent(id)}/feedback/${encodeURIComponent(feedbackId)}`,
    { method: 'DELETE' },
  )
}

export function getAnalytics(id) {
  return request(`/publications/${encodeURIComponent(id)}/analytics`)
}

export function deletePublication(id) {
  return request(`/publications/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export function likePublication(id) {
  return request(`/publications/${encodeURIComponent(id)}/like`, { method: 'POST' })
}

export function unlikePublication(id) {
  return request(`/publications/${encodeURIComponent(id)}/like`, { method: 'DELETE' })
}

export function remixPublication(id, version) {
  const body = {}
  if (version != null) body.version = version
  return request(`/publications/${encodeURIComponent(id)}/remix`, { method: 'POST', body })
}

export function emitPlayPublication(detail) {
  const payload = {
    publicationId: String(detail.publicationId || ''),
    version: Number(detail.version),
    title: String(detail.title || ''),
  }
  window.dispatchEvent(new CustomEvent(PLAY_PUBLICATION_EVENT, { detail: payload }))
  return payload
}

export function emitRemixPublication(detail) {
  const payload = {
    publicationId: String(detail.publicationId || ''),
    version: Number(detail.version),
    scenarioId: String(detail.scenarioId || ''),
    title: String(detail.title || ''),
    scenario: detail.scenario || null,
  }
  window.dispatchEvent(new CustomEvent(REMIX_PUBLICATION_EVENT, { detail: payload }))
  return payload
}

export function onPlayPublication(handler) {
  const wrapped = (event) => handler(event.detail)
  window.addEventListener(PLAY_PUBLICATION_EVENT, wrapped)
  return () => window.removeEventListener(PLAY_PUBLICATION_EVENT, wrapped)
}

export function onRemixPublication(handler) {
  const wrapped = (event) => handler(event.detail)
  window.addEventListener(REMIX_PUBLICATION_EVENT, wrapped)
  return () => window.removeEventListener(REMIX_PUBLICATION_EVENT, wrapped)
}
