import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { api, ApiError, configureClient, loginUrl, post, type Schemas } from '../api/client'
import { ReauthDialog } from '../components/ReauthDialog'
import { AuthContext, type Auth, type AuthStatus } from './context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [username, setUsername] = useState<string | null>(null)
  const [reauth, setReauth] = useState<((ok: boolean) => void) | null>(null)
  const navigate = useNavigate()
  const loc = useLocation()
  const here = useRef(loc.pathname + loc.search)
  useEffect(() => {
    here.current = loc.pathname + loc.search
  }, [loc])

  const refresh = useCallback(async () => {
    try {
      const s = await api<Schemas['SetupState']>('/api/auth/setup', { mode: 'public' })
      if (s.setup_required) {
        setStatus('setup')
        return
      }
      const me = await api<Schemas['SessionInfo']>('/api/auth/session', { mode: 'inline' })
      setUsername(me.username)
      setStatus('authed')
    } catch (e) {
      setUsername(null)
      // Only a 401 on the session probe means "signed out". Anything else (a rejected fetch, a proxy 502) is
      // a server that did not answer, and sending that visitor to the login form would misreport it.
      setStatus(e instanceof ApiError && e.status === 401 ? 'anon' : 'unreachable')
    }
  }, [])

  useEffect(() => {
    configureClient({
      onUnauthorized: () => {
        setUsername(null)
        setStatus('anon')
        navigate(loginUrl(here.current), { replace: true })
      },
      requestReauth: () => new Promise<boolean>((resolve) => setReauth(() => resolve)),
    })
  }, [navigate])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the initial session probe
    void refresh()
  }, [refresh])

  const value = useMemo<Auth>(
    () => ({
      status,
      username,
      refresh,
      login: async (body) => {
        const r = await post<Schemas['LoginResult']>('/api/auth/login', body, 'public')
        await refresh()
        return r
      },
      logout: async () => {
        try {
          await post('/api/auth/logout', undefined, 'inline')
        } finally {
          setUsername(null)
          setStatus('anon')
        }
      },
    }),
    [status, username, refresh],
  )

  return (
    <AuthContext.Provider value={value}>
      {children}
      {reauth && (
        <ReauthDialog
          onDone={(ok) => {
            reauth(ok)
            setReauth(null)
          }}
        />
      )}
    </AuthContext.Provider>
  )
}
