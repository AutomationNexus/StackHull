import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { api, ApiError, configureClient, loginUrl, post, type Schemas } from '../api/client'
import { ReauthDialog } from '../components/ReauthDialog'
import { AuthContext, type Auth, type AuthStatus } from './context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [username, setUsername] = useState<string | null>(null)
  // Every call that hit `reauth_required` while the dialog is open waits here, and the one answer settles
  // them all. A single slot let a second gated call replace the first resolver, so the first never settled.
  const waiting = useRef<((ok: boolean) => void)[]>([])
  const [reauthOpen, setReauthOpen] = useState(false)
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
      requestReauth: () => new Promise<boolean>((resolve) => {
        waiting.current.push(resolve)
        setReauthOpen(true)
      }),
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
      {reauthOpen && (
        <ReauthDialog
          onDone={(ok) => {
            const answered = waiting.current
            waiting.current = []
            setReauthOpen(false)
            for (const resolve of answered) resolve(ok)
          }}
        />
      )}
    </AuthContext.Provider>
  )
}
