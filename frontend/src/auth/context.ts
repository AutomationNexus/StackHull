import { createContext, useContext } from 'react'
import type { Schemas } from '../api/client'

export type AuthStatus = 'loading' | 'setup' | 'anon' | 'authed'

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
