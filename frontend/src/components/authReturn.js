// Para onde voltar depois do login. Quem abre /entrar/CODIGO sem sessão passa
// pelo /login e precisa cair de novo no convite, não na Home.

/** Caminho interno pedido antes do login, ou '/'. Só aceita rota do próprio app:
 * começa com uma barra só, não é o /login e não carrega esquema nem host. */
export function returnPath(from) {
  const path = typeof from === 'string'
    ? from
    : `${from?.pathname || ''}${from?.search || ''}${from?.hash || ''}`
  if (!path.startsWith('/') || path.startsWith('//') || path.includes('\\')) return '/'
  if (path === '/login' || path.startsWith('/login?') || path.startsWith('/login/')) return '/'
  return path
}

/** `state` do <Navigate to="/login">: guarda de onde a pessoa veio. */
export function loginState(location) {
  const from = returnPath(location)
  return from === '/' ? undefined : { from }
}
