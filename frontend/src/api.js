// Wrapper de fetch para a API (contrato: docs/openapi.yaml — fonte da verdade).
// Base: `${API_BASE}/api` — em dev o Vite faz proxy p/ http://127.0.0.1:8000 e
// em produção local o próprio FastAPI serve o build na mesma origem (API_BASE='').
// Deploy na Vercel: build com VITE_API_BASE_URL=https://<host-do-backend> faz
// as chamadas irem para esse host (CORS liberado via cors_origins no backend).
// Erros seguem o shape {"error": {"code", "message"}} do contrato.
//
// Auth: toda chamada leva "Authorization: Bearer <token>" (localStorage, ver
// auth.js). Em 401 (fora do próprio login): clearToken() + evento
// 'aidl:unauthorized', que o AuthGate escuta para voltar ao /login.

import { clearToken, getToken } from './auth.js'

// Prefixo absoluto opcional da API (deploy do frontend fora do backend).
// '' (default) = mesma origem — comportamento local inalterado.
const viteEnv = import.meta.env ?? {}
export const API_BASE = String(viteEnv.VITE_API_BASE_URL || '').replace(/\/+$/, '')

export class ApiError extends Error {
  constructor(status, code, message, hint = '') {
    super(message)
    this.name = 'ApiError'
    this.status = status // 0 = backend fora do ar / falha de rede
    this.code = code
    this.hint = hint
  }
}

// 401 em qualquer rota (exceto o login): sessão inválida/expirada → derruba
// o token e avisa o AuthGate (que navega para /login).
export function notifyUnauthorized() {
  clearToken()
  try {
    window.dispatchEvent(new Event('aidl:unauthorized'))
  } catch { /* ignora */ }
}

function authHeaders(extra) {
  const headers = { ...(extra || {}) }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  return headers
}

function qs(params) {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v != null && v !== '') p.set(k, v)
  }
  const s = p.toString()
  return s ? `?${s}` : ''
}

function ttsPayload(text, voice, extra) {
  const body = { text }
  if (voice) body.voice = voice
  if (extra && typeof extra === 'object') {
    if (extra.emotion) body.emotion = extra.emotion
    if (extra.adventureId) body.adventure_id = extra.adventureId
  }
  return body
}

async function postTts(path, text, voice, extra) {
  try {
    return await fetch(`${API_BASE}/api${path}`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(ttsPayload(text, voice, extra)),
      signal: extra?.signal,
    })
  } catch (e) {
    if (e.name === 'AbortError') throw e
    throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
  }
}

function isWavContentType(contentType) {
  const ct = (contentType || '').toLowerCase()
  return ct.includes('audio/wav') || ct.includes('audio/x-wav') || ct.includes('audio/wave')
}

// Reinício do servidor (um deploy) deixa o proxy respondendo 502 por alguns
// segundos. Em 03/12/2026 o botão de retrato caiu nessa janela e só mostrou
// "Request failed (502)". O pedido espera o servidor voltar e tenta de novo.
const RESTART_WAITS_MS = [1000, 2000, 3000, 4000, 5000, 5000, 5000]

// 502 sem JSON é do proxy: o servidor não chegou a receber o pedido, então
// repetir é seguro em qualquer método. 503 e 504 só em leitura: num 504 o
// servidor pode ainda estar executando o pedido.
function serverRestarting(res, method) {
  const gateway = res.status === 502
    || (method === 'GET' && (res.status === 503 || res.status === 504))
  return gateway && !(res.headers.get('content-type') || '').includes('application/json')
}

function pause(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const timer = setTimeout(resolve, ms)
    signal?.addEventListener('abort', () => {
      clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    }, { once: true })
  })
}

async function parseError(res) {
  let code = 'http_error'
  let message = `O pedido falhou (${res.status})`
  let hint = ''
  if (res.status === 502 && !(res.headers.get('content-type') || '').includes('application/json')) {
    return new ApiError(502, 'server_restarting',
      'O servidor está reiniciando. Tente de novo em alguns segundos.')
  }
  try {
    const data = await res.json()
    if (data?.error?.code) code = data.error.code
    if (data?.error?.message) message = data.error.message
    if (data?.error?.hint) hint = data.error.hint
  } catch { /* resposta não-JSON: mantém mensagem padrão */ }
  return new ApiError(res.status, code, message, hint)
}

export async function request(path, { method = 'GET', body, signal, headers } = {}) {
  const extra = headers || {}
  let res
  for (let attempt = 0; ; attempt += 1) {
    try {
      res = await fetch(`${API_BASE}/api${path}`, {
        method,
        // FormData (upload multipart) define o próprio Content-Type com boundary
        headers: body instanceof FormData
          ? authHeaders(extra)
          : authHeaders({ 'Content-Type': 'application/json', ...extra }),
        body: body instanceof FormData ? body : body != null ? JSON.stringify(body) : undefined,
        signal,
      })
    } catch (e) {
      if (e.name === 'AbortError') throw e
      throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
    }
    if (attempt >= RESTART_WAITS_MS.length || !serverRestarting(res, method)) break
    await pause(RESTART_WAITS_MS[attempt], signal)
  }
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/auth/login')) notifyUnauthorized()
    throw await parseError(res)
  }
  if (res.status === 204) return null
  // 200 com corpo não-JSON = backend antigo servindo o index.html do fallback SPA
  // (rota inexistente cai no StaticFiles). Sem este guarda o usuário via o erro
  // críptico "Unexpected token '<' ... is not valid JSON".
  const contentType = res.headers.get('content-type') || ''
  if (!contentType.includes('application/json')) {
    throw new ApiError(res.status, 'invalid_response',
      'O servidor devolveu uma resposta que não é JSON — deve estar numa versão antiga. Reinicie (parar.bat → iniciar.bat).')
  }
  return res.json()
}

export const api = {
  // ------------------------------------------------------------------ auth
  login: (username, password) =>
    request('/auth/login', { method: 'POST', body: { username, password } }),
  checkAuth: () => request('/auth/check'),
  changePassword: (current_password, new_password) =>
    request('/auth/password', { method: 'POST', body: { current_password, new_password } }),
  listUsers: () => request('/users'),
  createUser: (username, password) =>
    request('/users', { method: 'POST', body: { username, password } }),
  deleteUser: (username) => request(`/users/${encodeURIComponent(username)}`, { method: 'DELETE' }),
  resetUserPassword: (username, password) =>
    request(`/users/${encodeURIComponent(username)}/password`, { method: 'PUT', body: { password } }),

  // ------------------------------------------------------------- rulesets
  // GET /rulesets: array de {id, name, description, rules, builtin, ...}.
  // POST /adventures/{id}/rulesets/apply {ruleset_id, mode?: replace|append}
  // devolve o registro da aventura (character_rules incluso), sem ações/cards.
  listRulesets: async () => {
    const data = await request('/rulesets')
    if (Array.isArray(data)) return data
    if (Array.isArray(data?.rulesets)) return data.rulesets
    return []
  },
  getRuleset: (id) => request(`/rulesets/${encodeURIComponent(id)}`),
  createRuleset: ({ name, description = '', rules }) =>
    request('/rulesets', { method: 'POST', body: { name, description, rules } }),
  updateRuleset: (id, payload) =>
    request(`/rulesets/${encodeURIComponent(id)}`, { method: 'PUT', body: payload }),
  deleteRuleset: (id) =>
    request(`/rulesets/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  applyRuleset: (adventureId, rulesetId, mode = 'replace') =>
    request(`/adventures/${adventureId}/rulesets/apply`, {
      method: 'POST',
      body: { ruleset_id: rulesetId, mode },
    }),

  // ------------------------------------------------------------- sim / vida
  simGet: (id) => request(`/adventures/${id}/sim`),
  simHud: (id, opts) => request(`/adventures/${id}/sim/hud`, opts),
  simSetPack: (id, pack) =>
    request(`/adventures/${id}/sim/pack`, { method: 'PUT', body: { pack } }),
  simSetLife: (id, enabled, wage = 5) =>
    request(`/adventures/${id}/sim/life`, { method: 'PUT', body: { enabled, wage_per_hour: wage } }),
  simAdvance: (id, minutes, activity) =>
    request(`/adventures/${id}/sim/life/advance`, { method: 'POST', body: { minutes, activity } }),
  simSetPlayback: (id, running, speed) =>
    request(`/adventures/${id}/sim/life/playback`, {
      method: 'PUT', body: { running, speed },
    }),
  simStep: (id, minutes = 60) =>
    request(`/adventures/${id}/sim/life/step`, { method: 'POST', body: { minutes } }),
  // Chave nova a cada clique: a mesma chave não aplica o tempo duas vezes.
  simCatchup: (id, minutes = 1440) =>
    request(`/adventures/${id}/sim/life/catchup`, { method: 'POST', body: { minutes, key: `manual:${Date.now()}` } }),
  // O jogador viu "Notícias e boatos": nenhuma fica marcada como nova.
  simNewsSeen: (id) =>
    request(`/adventures/${id}/sim/news/seen`, { method: 'POST', body: {} }),
  simPutActor: (id, body) =>
    request(`/adventures/${id}/sim/actor`, { method: 'PUT', body }),
  simEnrichItems: (id) =>
    request(`/adventures/${id}/sim/items/enrich`, { method: 'POST', body: {} }),
  simRoll: (id, expr, mode = '') =>
    request(`/adventures/${id}/sim/roll`, { method: 'POST', body: { expr, mode } }),
  simAction: (id, body) =>
    request(`/adventures/${id}/sim/action`, { method: 'POST', body }),

  // ------------------------------------------------------------- scenarios
  listScenarios: (params = {}) => request(`/scenarios${qs(params)}`),
  getScenario: (id) => request(`/scenarios/${id}`),
  createScenario: (payload) => request('/scenarios', { method: 'POST', body: payload }),
  updateScenario: (id, payload) => request(`/scenarios/${id}`, { method: 'PATCH', body: payload }),
  deleteScenario: (id) => request(`/scenarios/${id}`, { method: 'DELETE' }),

  // ------------------------------------------------------------ adventures
  listAdventures: () => request('/adventures'),
  getAdventure: (id) => request(`/adventures/${id}`),
  getEventHistory: (id, { after = 0, limit = 100 } = {}) =>
    request(`/adventures/${id}/events/history${qs({ after, limit })}`),
  createAdventure: (payload) => request('/adventures', { method: 'POST', body: payload }),
  createAdventureFromDraft: (payload) =>
    request('/adventures/from-draft', { method: 'POST', body: payload }),
  updateAdventure: (id, payload) => request(`/adventures/${id}`, { method: 'PATCH', body: payload }),
  // Compartilhamento + jogo por turno. POST/DELETE devolvem o mesmo dict de getSharing.
  getSharing: (id) => request(`/adventures/${id}/sharing`),
  shareAdventure: (id, username) =>
    request(`/adventures/${id}/sharing`, { method: 'POST', body: { username } }),
  unshareAdventure: (id, username) =>
    request(`/adventures/${id}/sharing/${encodeURIComponent(username)}`, { method: 'DELETE' }),
  // DM: jogador manda JSON (202). Aprovar reabre o stream de /action.
  listIntents: (id, status = 'pending') =>
    request(`/adventures/${id}/intents${qs({ status })}`),
  postAction: (id, payload) =>
    request(`/adventures/${id}/action`, { method: 'POST', body: payload }),
  rejectIntent: (id, intentId) =>
    request(`/adventures/${id}/intents/${encodeURIComponent(intentId)}/reject`, { method: 'POST' }),
  approveIntent: (id, intentId, handlers = {}) => import('./sse.js').then(
    ({ streamGeneration }) => streamGeneration(
      `/adventures/${id}/intents/${encodeURIComponent(intentId)}/approve`,
      handlers,
    ),
  ),
  // Ficha do jogador nesta aventura. GET → {card|null}; PUT devolve o card.
  getCharacter: (id) => request(`/adventures/${id}/character`),
  saveCharacter: (id, payload) =>
    request(`/adventures/${id}/character`, { method: 'PUT', body: payload }),
  getCharacters: (id) => request(`/adventures/${id}/characters`),
  // Cross-check: ficha ↔ retrato ↔ imagem ↔ memória ↔ embedding.
  // GET → relatório das 6 verificações; POST → repara uma delas.
  getConsistency: (id) => request(`/adventures/${id}/consistency`),
  repairConsistency: (id, check) =>
    request(`/adventures/${id}/consistency/repair`, { method: 'POST', body: { check } }),
  deleteAdventure: (id) => request(`/adventures/${id}`, { method: 'DELETE' }),
  undo: (id) => request(`/adventures/${id}/undo`, { method: 'POST' }),
  cancelGeneration: (id) =>
    request(`/adventures/${id}/generation/cancel`, { method: 'POST' }),
  // Download autenticado do .zip (Âncoras <a href> não levam o header Bearer).
  downloadExport: async (id) => {
    let res
    try {
      res = await fetch(`${API_BASE}/api/adventures/${id}/export`, { headers: authHeaders() })
    } catch {
      throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
    }
    if (!res.ok) {
      if (res.status === 401) notifyUnauthorized()
      throw await parseError(res)
    }
    return res.blob()
  },
  // Backup completo (todas as aventuras) num único .zip — mesmo padrão do downloadExport.
  downloadBackupAll: async () => {
    let res
    try {
      res = await fetch(`${API_BASE}/api/adventures/export`, { headers: authHeaders() })
    } catch {
      throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
    }
    if (!res.ok) {
      if (res.status === 401) notifyUnauthorized()
      throw await parseError(res)
    }
    return res.blob()
  },

  // --------------------------------------------------------------- actions
  patchAction: (id, text) => request(`/actions/${id}`, { method: 'PATCH', body: { text } }),

  // ----------------------------------------------------------------- cards
  listCards: (advId, params = {}) => request(`/adventures/${advId}/cards${qs(params)}`),
  createCard: (advId, payload) => request(`/adventures/${advId}/cards`, { method: 'POST', body: payload }),
  updateCard: (advId, cardId, payload, { signal } = {}) =>
    request(`/adventures/${advId}/cards/${cardId}`, { method: 'PATCH', body: payload, signal }),
  deleteCard: (advId, cardId) =>
    request(`/adventures/${advId}/cards/${cardId}`, { method: 'DELETE' }),
  bulkCards: (advId, payload) =>
    request(`/adventures/${advId}/cards/bulk`, { method: 'POST', body: payload }),

  listCharacterCatalog: ({ signal } = {}) => request('/character-catalog', { signal }),
  createCatalogCharacter: (payload) => request('/character-catalog', { method: 'POST', body: payload }),
  updateCatalogCharacter: (id, payload) =>
    request(`/character-catalog/${encodeURIComponent(id)}`, { method: 'PATCH', body: payload }),
  prepareCatalogCharacter: (id) =>
    request(`/character-catalog/${encodeURIComponent(id)}/prepare`, { method: 'POST' }),
  castCatalogCharacter: (advId, id, memoryFromCardId) =>
    request(`/adventures/${encodeURIComponent(advId)}/character-catalog/${encodeURIComponent(id)}/cast`, {
      method: 'POST', body: memoryFromCardId ? { memory_from_card_id: memoryFromCardId } : {},
    }),

  // ----------------------------------------------------- assets / jobs (v0.3.0)
  // Fila assíncrona de assets (retratos de NPC etc.) — ver docs do pipeline.
  listJobs: (advId, status) => request(`/adventures/${advId}/jobs${qs({ status })}`),
  cancelJob: (advId, jobId) =>
    request(`/adventures/${advId}/jobs/${jobId}`, { method: 'DELETE' }),
  regeneratePortrait: (advId, cardId, body) =>
    request(`/adventures/${advId}/cards/${cardId}/portrait`, { method: 'POST', body }),
  generateTurnaround: (advId, cardId, force = false) =>
    request(`/adventures/${advId}/cards/${cardId}/turnaround`, {
      method: 'POST', body: { force },
    }),
  uploadReference: (advId, cardId, file, mode) => {
    const body = new FormData()
    body.append('file', file)
    body.append('mode', mode || 'reference')
    return request(`/adventures/${advId}/cards/${cardId}/reference`, { method: 'PUT', body })
  },
  resolveLikeness: (advId, cardId, { title, force = false } = {}) =>
    request(`/adventures/${advId}/cards/${cardId}/likeness/resolve${qs({
      title: title || undefined,
      force: force ? 'true' : undefined,
    })}`, { method: 'POST' }),
  setPrimaryReference: (advId, cardId, imagePath) =>
    request(`/adventures/${advId}/cards/${cardId}/reference/primary`, {
      method: 'POST', body: { image_path: imagePath },
    }),
  deleteReference: (advId, cardId) =>
    request(`/adventures/${advId}/cards/${cardId}/reference`, { method: 'DELETE' }),
  deletePortrait: (advId, cardId) =>
    request(`/adventures/${advId}/cards/${cardId}/portrait`, { method: 'DELETE' }),
  generateAllPortraits: (advId) =>
    request(`/adventures/${advId}/portraits`, { method: 'POST' }),
  // Fundo do lugar atual + elenco com retrato. Enfileira a pintura se o
  // lugar ou o clima mudou; polling no mesmo endpoint enquanto pending.
  syncScene: (advId, { retry = false } = {}) =>
    request(`/adventures/${advId}/scene`, { method: 'POST', body: retry ? { retry: true } : {} }),
  // v0.5.0 — ficha estruturada do NPC (síncronos, ver docs/openapi.yaml).
  enrichCard: (advId, cardId, { webSearch = false } = {}) =>
    request(`/adventures/${advId}/cards/${cardId}/enrich`, { method: 'POST', body: { web_search: webSearch } }),
  regenerateCard: (advId, cardId, body) =>
    request(`/adventures/${advId}/cards/${cardId}/regenerate`, { method: 'POST', body }),
  listNpcMemories: (advId, cardId) =>
    request(`/adventures/${advId}/cards/${cardId}/memories`),
  simulateDay: (advId) =>
    request(`/adventures/${advId}/life/tick`, { method: 'POST' }),
  getMap: (advId) => request(`/adventures/${advId}/map`),
  getJournal: (advId, limit = 40) => request(`/adventures/${advId}/journal${qs({ limit })}`),
  travelTo: (advId, cardId) => request(`/adventures/${advId}/map/travel/${cardId}`, { method: 'POST', body: {} }),
  generateLocation: (advId, payload) => request(`/adventures/${advId}/map/locations`, { method: 'POST', body: payload }),
  generateLocationImage: (advId, cardId, reference = '') => request(`/adventures/${advId}/map/locations/${cardId}/image`, { method: 'POST', body: { reference } }),
  setWorldType: (advId, worldType) => request(`/adventures/${advId}/map/world-type`, { method: 'POST', body: { world_type: worldType } }),

  // ---------------------------------------------------------------- memory
  getMemory: (advId) => request(`/adventures/${advId}/memory`),
  putMemory: (advId, payload) => request(`/adventures/${advId}/memory`, { method: 'PUT', body: payload }),
  listMemories: (advId) => request(`/adventures/${advId}/memories`),
  createMemory: (advId, payload) => request(`/adventures/${advId}/memories`, { method: 'POST', body: payload }),
  patchMemory: (advId, memoryId, payload) =>
    request(`/adventures/${advId}/memories/${memoryId}`, { method: 'PATCH', body: payload }),
  deleteMemory: (advId, memoryId) =>
    request(`/adventures/${advId}/memories/${memoryId}`, { method: 'DELETE' }),
  regenerateMemories: (advId) =>
    request(`/adventures/${advId}/memories/regenerate`, { method: 'POST' }),


  // ---------------------------------------------------------------- import
  importBackup: (file) => {
    const fd = new FormData()
    fd.append('file', file)
    return request('/import/aidungeon', { method: 'POST', body: fd })
  },

  // ----------------------------------------------------- settings / health
  getLlmSettings: () => request('/settings/llm'),
  putLlmSettings: (payload) => request('/settings/llm', { method: 'PUT', body: payload }),
  getProviderPresets: () => request('/settings/providers'),
  getProviderProfiles: () => request('/settings/profiles'),
  createProviderProfile: (payload) => request('/settings/profiles', { method: 'POST', body: payload }),
  updateProviderProfile: (id, payload) =>
    request(`/settings/profiles/${encodeURIComponent(id)}`, { method: 'PUT', body: payload }),
  deleteProviderProfile: (id) =>
    request(`/settings/profiles/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  activateProviderProfile: (id, kinds = null) =>
    request(`/settings/profiles/${encodeURIComponent(id)}/activate`, {
      method: 'POST',
      body: kinds ? { kinds } : {},
    }),
  captureCurrentProfile: (payload) =>
    request('/settings/profiles/capture-current', { method: 'POST', body: payload }),
  discoverModels: (payload) => request('/settings/models/discover', { method: 'POST', body: payload }),
  healthLlm: () => request('/health/llm'),
  healthVoice: () => request('/health/voice'),
  healthImage: () => request('/health/image'),
  healthEmbeddings: () => request('/health/embeddings'),
  getVoiceSettings: () => request('/settings/voice'),
  putVoiceSettings: (payload) => request('/settings/voice', { method: 'PUT', body: payload }),
  getEmbeddingsSettings: () => request('/settings/embeddings'),
  putEmbeddingsSettings: (payload) => request('/settings/embeddings', { method: 'PUT', body: payload }),
  getScriptingSettings: () => request('/settings/scripting'),
  putScriptingSettings: (payload) => request('/settings/scripting', { method: 'PUT', body: payload }),
  getRuntimeSettings: () => request('/settings/runtime'),
  // Biblioteca dinâmica de modelos (admin): busca nos catálogos e download.
  getModelLibrary: () => request('/models/library'),
  searchModels: (source, kind, q) =>
    request(`/models/search?source=${encodeURIComponent(source)}&kind=${encodeURIComponent(kind)}&q=${encodeURIComponent(q)}`),
  listRepoFiles: (repo) => request(`/models/files?repo=${encodeURIComponent(repo)}`),
  addLibraryModel: (payload) => request('/models/library', { method: 'POST', body: payload }),
  updateLibraryModel: (kind, id, payload) =>
    request(`/models/library/${kind}/${encodeURIComponent(id)}`, { method: 'PATCH', body: payload }),
  deleteLibraryModel: (kind, id) =>
    request(`/models/library/${kind}/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  addModelLora: (id, payload) =>
    request(`/models/library/image/${encodeURIComponent(id)}/loras`, { method: 'POST', body: payload }),
  putModelKeys: (payload) => request('/models/keys', { method: 'PUT', body: payload }),
  installModel: (kind, id) => request('/models/install', { method: 'POST', body: { kind, id } }),
  getModelInstall: () => request('/models/install'),
  useNarrator: (id = null) => request('/models/narrator', { method: 'POST', body: { id } }),
  // Voz: onde roda e com quais modelos (admin).
  getVoiceRuntime: () => request('/voice-runtime'),
  putVoiceRuntime: (payload) => request('/voice-runtime', { method: 'PUT', body: payload }),
  installVoiceRuntime: (activate = false) =>
    request('/voice-runtime/install', { method: 'POST', body: { activate } }),
  // Colab ligado pela API do Google (admin).
  getColab: () => request('/colab'),
  getColabStatus: () => request('/colab/status'),
  putColabClient: (payload) => request('/colab/client', { method: 'PUT', body: payload }),
  getColabAuthUrl: () => request('/colab/auth-url'),
  finishColabAuth: (pasted) => request('/colab/auth', { method: 'POST', body: { pasted } }),
  disconnectColab: () => request('/colab/auth', { method: 'DELETE' }),
  startColab: (spec) => request('/colab/start', {
    method: 'POST', body: { ...spec, project_url: window.location.origin },
  }),
  stopColab: (name = '') => request('/colab/stop', { method: 'POST', body: { name } }),
  estimateColab: (payload) => request('/colab/estimate', { method: 'POST', body: payload }),
  putColabNotify: (payload) => request('/colab/notify', { method: 'PUT', body: payload }),
  testColabNotify: () => request('/colab/notify/test', { method: 'POST' }),
  putRuntimeSettings: (payload) => request('/settings/runtime', { method: 'PUT', body: payload }),
  // .ipynb autenticado. <a href> não envia Bearer — mesmo padrão de downloadExport.
  // text/html aqui é o fallback SPA, não um notebook.
  downloadRuntimeNotebook: async () => {
    let res
    try {
      // O Colab chama de volta este endereço quando não há project_url salvo.
      const origin = encodeURIComponent(window.location.origin)
      res = await fetch(`${API_BASE}/api/runtime/notebook?project_url=${origin}`, { headers: authHeaders() })
    } catch {
      throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
    }
    if (!res.ok) {
      if (res.status === 401) notifyUnauthorized()
      throw await parseError(res)
    }
    const contentType = (res.headers.get('content-type') || '').toLowerCase()
    const blob = await res.blob()
    let html = contentType.includes('text/html')
    if (!html && !contentType) {
      const head = (await blob.slice(0, 80).text()).trimStart()
      html = head.startsWith('<')
    }
    if (html) {
      throw new ApiError(
        res.status,
        'invalid_response',
        'O servidor devolveu uma resposta que não é um notebook — deve estar numa versão antiga.',
      )
    }
    return blob
  },


  // --------------------------------------------------------- assistant (v2)
  // Gera rascunho estruturado de cenário a partir de uma ideia (não persiste).
  assistantScenario: ({
    brief,
    language,
    genre,
    tone,
    pov,
    protagonist_name,
    protagonist_role,
    protagonist_appearance,
    protagonist_description,
    ruleset_name,
    ruleset_rules,
    image_style,
    card_count,
    web_search_mode,
    signal,
  } = {}) =>
    request('/assistant/scenario', {
      method: 'POST',
      // JSON.stringify omite chaves undefined.
      body: {
        brief,
        language,
        genre,
        tone,
        pov,
        protagonist_name,
        protagonist_role,
        protagonist_appearance,
        protagonist_description,
        ruleset_name,
        ruleset_rules,
        image_style,
        card_count,
        web_search_mode,
      },
      signal,
    }),
  // Regenera um campo do rascunho (resposta: {field, value} ou {field, story_cards}).
  assistantGenerate: (body, { signal } = {}) =>
    request('/assistant/generate', { method: 'POST', body, signal }),
  assistantField: ({ field, brief, current, draft, language, instruction, web_search } = {}) =>
    request('/assistant/field', {
      method: 'POST',
      body: { field, brief, current, draft, language, instruction, web_search },
    }),
  assistantCard: ({
    concept,
    card_type = 'character',
    adventure_id,
    draft,
    current_card,
    instruction,
    web_search,
    language,
  } = {}) =>
    request('/assistant/card', {
      method: 'POST',
      body: { concept, card_type, adventure_id, draft, current_card, instruction, web_search, language },
    }),
  assistantSyncPlot: ({ adventure_id, instruction, language } = {}) =>
    request('/assistant/sync-plot', {
      method: 'POST',
      body: { adventure_id, instruction, language },
    }),

  // ------------------------------------------------------------ images (v2)
  // Ação "See": 202 na hora. A pintura segue no job; a tela consulta o GET.
  see: (advId, { action_seq, extra_prompt, variation } = {}) =>
    request(`/adventures/${advId}/see${qs({ variation })}`, {
      method: 'POST',
      body: extra_prompt ? { action_seq, extra_prompt } : { action_seq },
      headers: { Prefer: 'respond-async' },
    }),
  // Image-to-video: 202 {job_id}. O MP4 chega no SSE clip_ready.
  requestClip: (advId, { image_id, prompt } = {}, { signal } = {}) =>
    request(`/adventures/${advId}/clips`, {
      method: 'POST',
      body: { image_id, prompt },
      headers: { Prefer: 'respond-async' },
      signal,
    }),
  getAdventureJob: (advId, jobId) => request(`/adventures/${advId}/jobs/${jobId}`),
  cancelJob: (jobId) => request(`/jobs/${jobId}/cancel`, { method: 'POST' }),
  // Sugestões de próxima ação ("choices") — {"choices": [{type, text}]}.
  getChoices: (advId) => request(`/adventures/${advId}/choices`, { method: 'POST' }),

  // ------------------------------------------- controles dinâmicos (v0.7.0)
  // Manifesto gerado pela IA: {tabs, widgets} + estado dos widgets (ui_state).
  getUiProfile: (advId) => request(`/adventures/${advId}/ui-profile`),
  generateUiProfile: (advId) =>
    request(`/adventures/${advId}/ui-profile`, { method: 'POST' }),
  putUiState: (advId, state) =>
    request(`/adventures/${advId}/ui-state`, { method: 'PUT', body: { state } }),
  getImageSettings: () => request('/settings/image'),
  putImageSettings: (payload) => request('/settings/image', { method: 'PUT', body: payload }),
  getImageBudget: (query) => {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries(query || {})) {
      if (value != null) params.set(key, String(value))
    }
    return request(`/settings/image/budget?${params.toString()}`)
  },
  // Fetch autenticado da imagem (<img> não envia o header Bearer — ver downloadExport).
  fetchImageBlob: async (imageId) => {
    let res
    try {
      res = await fetch(`${API_BASE}/api/images/${imageId}`, { headers: authHeaders() })
    } catch {
      throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
    }
    if (!res.ok) {
      if (res.status === 401) notifyUnauthorized()
      throw await parseError(res)
    }
    return res.blob()
  },
  fetchReferenceBlob: async (advId, cardId, index = 0) => {
    let res
    try {
      res = await fetch(
        `${API_BASE}/api/adventures/${advId}/cards/${cardId}/reference?index=${encodeURIComponent(index)}`,
        { headers: authHeaders() },
      )
    } catch {
      throw new ApiError(0, 'network_error', 'Não foi possível conectar ao servidor do jogo.')
    }
    if (!res.ok) {
      if (res.status === 401) notifyUnauthorized()
      throw await parseError(res)
    }
    return res.blob()
  },

  // ------------------------------------------------------------- voice (v0.4.0)
  // TTS (Supertonic) + STT (Whisper) via stack de voz da VM — contrato v0.4.0.
  voice: {
    // GET /voices → {voices: [...], cloned: [...], narrator_voice: "M1"}.
    list: ({ signal } = {}) => request('/voices', { signal }),
    // POST /tts/plan → {segments: [{text, voice, emotion}]}: a narração em
    // trechos na ordem; voice null é o narrador, as falas de um NPC com voz
    // no card saem com a voz dele.
    plan: (text, adventureId, { signal } = {}) => request('/tts/plan', {
      method: 'POST',
      body: { text, adventure_id: adventureId || null },
      signal,
    }),
    clone: (file, name, refText, { signal } = {}) => {
      const fd = new FormData()
      fd.append('file', file, file.name || 'voice.webm')
      fd.append('name', name)
      fd.append('ref_text', refText || '')
      return request('/voices/clone', { method: 'POST', body: fd, signal })
    },
    remove: (id, { signal } = {}) => request(`/voices/${id}`, { method: 'DELETE', signal }),
    // POST /tts: sucesso = bytes de áudio (não-JSON!) → blob; erro = envelope
    // JSON {"error": {...}} (voice inválida, texto longo, voice_disabled etc.).
    // extra: { emotion, adventureId, signal } — com NPC identificado, usa a
    // emoção atribuída a ele; sem NPC, linha global → ficha → dica.
    tts: async (text, voice, extra) => {
      const res = await postTts('/tts', text, voice, extra)
      const contentType = res.headers.get('content-type') || ''
      // O back devolve MP3, ou WAV/OGG/FLAC quando o provedor só fala nesses.
      if (!res.ok || !contentType.startsWith('audio/')) {
        if (res.status === 401) notifyUnauthorized()
        throw await parseError(res)
      }
      return res.blob()
    },
    // POST /tts/stream: mesmo body de tts, Response audio/wav incremental.
    // O corpo fica por ler (PCM16 mono). extra.signal aborta o fetch.
    ttsStream: async (text, voice, extra) => {
      const res = await postTts('/tts/stream', text, voice, extra)
      const contentType = res.headers.get('content-type') || ''
      if (!res.ok || !isWavContentType(contentType)) {
        if (res.status === 401) notifyUnauthorized()
        throw await parseError(res)
      }
      return res
    },
    // POST /stt: multipart (campo 'file') → {"text": "..."}.
    // O nome acompanha o mime real (webm/mp4/ogg) — mandar tudo como
    // audio.webm faz o Whisper recusar um mp4 do Safari.
    // language: subtag do browser (pt, en…). Sem isso o servidor de voz
    // força português e uma fala em inglês volta vazia.
    stt: (blob, { signal, language } = {}) => {
      const fd = new FormData()
      const mime = blob.type || 'audio/webm'
      const ext = mime.includes('mp4') || mime.includes('m4a')
        ? 'm4a'
        : mime.includes('ogg')
          ? 'ogg'
          : mime.includes('wav')
            ? 'wav'
            : 'webm'
      fd.append('file', blob, `audio.${ext}`)
      const lang = (language || navigator.language || 'pt').slice(0, 2).toLowerCase()
      if (/^[a-z]{2}$/.test(lang)) fd.append('language', lang)
      return request('/stt', { method: 'POST', body: fd, signal })
    },
    getSettings: () => request('/settings/voice'),
    putSettings: (patch, { signal } = {}) => request('/settings/voice', { method: 'PUT', body: patch, signal }),
  },
}
