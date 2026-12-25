import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { api, ApiError, configureClient, describeError, isTransportError, loginUrl, post, type Schemas } from '../api/client'
import { ReauthDialog } from '../components/ReauthDialog'
import { AuthContext, type Auth, type AuthStatus } from './context'

/** A gateway's own answer while the daemon behind it is down or restarting: nobody at the app produced it. */
const GATEWAY = [502, 503, 504]
const LOGOUT_FAILED = 'Logging out failed: you may still be signed in. Try again.'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [username, setUsername] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [hostName, setHostName] = useState<string | null>(null)
  // Every call that hit `reauth_required` while the dialog is open waits here, and the one answer settles
  // them all. A single slot let a second gated call replace the first resolver, so the first never settled.
  const waiting = useRef<((ok: boolean) => void)[]>([])
  const [reauthOpen, setReauthOpen] = useState(false)
  const navigate = useNavigate()
  const loc = useLocation()
  const here = useRef(loc)
  useEffect(() => {
    here.current = loc
  }, [loc])

  const refresh = useCallback(async () => {
    try {
      const s = await api<Schemas['SetupState']>('/api/auth/setup', { mode: 'public' })
      setHostName(s.host_name?.trim() || null) // a failed probe keeps the last name: the tab need not lose it
      if (s.setup_required) {
        setError(null)
        setStatus('setup')
        return
      }
      const me = await api<Schemas['SessionInfo']>('/api/auth/session', { mode: 'inline' })
      setUsername(me.username)
      setError(null)
      setStatus('authed')
    } catch (e) {
      setUsername(null)
      // Only a 401 on the probe means "signed out". A probe that got no answer at all (a rejected fetch, an
      // unreadable body, or a proxy's own 502/503/504) is a server that is not listening, and sending that
      // visitor to the login form would misreport it. Any other answer is the live server's own failure: show
      // its message and error id instead of hiding them behind a "cannot reach" page.
      if (e instanceof ApiError && e.status === 401) {
        setError(null)
        setStatus('anon')
      } else if (isTransportError(e) || (e instanceof ApiError && GATEWAY.includes(e.status))) {
        setError(null)
        setStatus('unreachable')
      } else {
        setError(describeError(e))
        setStatus('error')
      }
    }
  }, [])

  useEffect(() => {
    configureClient({
      onUnauthorized: () => {
        setUsername(null)
        setError(null)
        setStatus('anon')
        const { pathname, search, hash } = here.current
        navigate(loginUrl(pathname + search, hash), { replace: true })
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
      hostName,
      error,
      refresh,
      login: async (body) => {
        const r = await post<Schemas['LoginResult']>('/api/auth/login', body, 'public')
        await refresh()
        return r
      },
      logout: async () => {
        try {
          await post('/api/auth/logout', undefined, 'inline')
        } catch (e) {
          // A 401 says there is no session left, which is what was asked for. After any other failure the session
          // may still be good, so the page stays signed in and says so: a login form here would be a false promise.
          if (!(e instanceof ApiError && e.status === 401)) {
            throw new ApiError(0, 'logout_failed', LOGOUT_FAILED, e instanceof ApiError ? e.detail : null)
          }
        }
        setUsername(null)
        setStatus('anon')
      },
    }),
    [status, username, hostName, error, refresh],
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
