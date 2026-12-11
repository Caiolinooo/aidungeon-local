// Sessão da SPA: token Bearer em localStorage ("aidl_token").
// O token é emitido por POST /api/auth/login (HMAC-SHA256, TTL de
// settings.auth.token_ttl_hours) e vai no header Authorization de toda
// chamada /api (ver api.js e sse.js).

const KEY = 'aidl_token'
// Entrar e sair avisam esta aba (as outras recebem o evento `storage` da
// chave acima): quem depende da sessão não precisa ficar olhando o relógio.
export const AUTH_EVENT = 'aidl:auth'
export const TOKEN_KEY = KEY

function announce() {
  try {
    if (typeof window !== 'undefined') window.dispatchEvent(new Event(AUTH_EVENT))
  } catch { /* ambiente sem janela */ }
}

export function getToken() {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null // storage indisponível (janela privada etc.)
  }
}

export function setToken(token) {
  try {
    localStorage.setItem(KEY, token)
  } catch { /* ignora */ }
  announce()
}

export function clearToken() {
  try {
    localStorage.removeItem(KEY)
  } catch { /* ignora */ }
  announce()
}
