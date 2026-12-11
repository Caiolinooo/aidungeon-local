import { useEffect, useRef, useState } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api.js'
import { clearToken, getToken } from '../auth.js'
import { loginState } from './authReturn.js'

// Guard das rotas protegidas:
//  - sem token → Navigate para /login, levando de onde a pessoa veio
//    (um convite /entrar/CODIGO volta para o convite depois do login);
//  - com token → valida UMA vez via GET /api/auth/check:
//      · ok → libera;
//      · 401 → clearToken + /login (token inválido/expirado);
//      · falha de rede/servidor → libera mesmo assim (o banner de "backend
//        fora do ar" das telas já cobre esse caso);
//  - qualquer 401 da API durante a sessão (evento 'aidl:unauthorized'
//    disparado por api.js/sse.js) → volta ao /login.
export default function AuthGate({ children }) {
  const navigate = useNavigate()
  const location = useLocation()
  const token = getToken()
  const [checked, setChecked] = useState(false)
  const back = loginState(location)
  const backRef = useRef(back)
  backRef.current = back

  useEffect(() => {
    const onUnauthorized = () => navigate('/login', { replace: true, state: backRef.current })
    window.addEventListener('aidl:unauthorized', onUnauthorized)
    return () => window.removeEventListener('aidl:unauthorized', onUnauthorized)
  }, [navigate])

  useEffect(() => {
    if (!token) return
    let cancelled = false
    api.checkAuth()
      .then(() => {
        if (!cancelled) setChecked(true)
      })
      .catch((e) => {
        if (cancelled) return
        if (e.status === 401) {
          clearToken()
          navigate('/login', { replace: true, state: backRef.current })
        } else {
          setChecked(true) // backend fora do ar: deixa seguir (banner cobre)
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, navigate])

  if (!token) return <Navigate to="/login" replace state={back} />
  if (!checked) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-zinc-500">
        Verificando sessão…
      </div>
    )
  }
  return children
}
