import { createContext, useContext } from 'react'
import type { Schemas } from '../api/client'

/** `unreachable`: the session probe got no usable answer (daemon down or restarting, proxy error). It is not
    `anon`: only a 401 means the visitor is signed out. */
export type AuthStatus = 'loading' | 'setup' | 'anon' | 'authed' | 'unreachable'

export interface Auth {
  status: AuthStatus
  username: string | null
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
