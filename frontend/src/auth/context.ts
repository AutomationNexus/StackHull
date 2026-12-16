import { createContext, useContext } from 'react'
import type { Schemas } from '../api/client'

/** `unreachable`: the session probe got no usable answer (daemon down or restarting, a proxy's own 502/503/504,
    an unreadable body). It is not `anon`: only a 401 means the visitor is signed out. `error`: the server did
    answer, but with a failure the operator should read (its message and error id) rather than a "cannot reach"
    page that hides it. */
export type AuthStatus = 'loading' | 'setup' | 'anon' | 'authed' | 'unreachable' | 'error'

export interface Auth {
  status: AuthStatus
  username: string | null
  /** This host's name from the public setup probe, for the tab title; `null` until it answers or when it has none. */
  hostName: string | null
  /** The server's own message for a failed session probe; set only while `status` is `error`. */
  error: string | null
  login: (body: Schemas['LoginBody']) => Promise<Schemas['LoginResult']>
  logout: () => Promise<void>
  refresh: () => Promise<void>
}

export const AuthContext = createContext<Auth | null>(null)

export function useAuth(): Auth {
  const a = useContext(AuthContext)
  if (!a) throw new Error('useAuth outside AuthProvider')
  return a
}
