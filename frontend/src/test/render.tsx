/* eslint-disable react-refresh/only-export-components -- test helpers, not app modules */
import { render } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { vi } from 'vitest'
import { AuthContext, type Auth } from '../auth/context'
import { AttentionProvider } from '../hooks/useAttention'
import { SystemInfoProvider } from '../hooks/useSystemInfo'

export function Where() {
  const l = useLocation()
  return <p data-testid="where">{l.pathname + l.search}</p>
}

export function auth(over: Partial<Auth> = {}): Auth {
  return {
    status: 'authed', username: 'admin', hostName: null, error: null, refresh: vi.fn(), logout: vi.fn(), login: vi.fn(), ...over,
  }
}

/** Render `ui` at `route` inside a router and a fixed auth value; extra routes show their path. */
export function renderAt(ui: ReactElement, route: string, path = '*', over: Partial<Auth> = {}) {
  return render(
    <AuthContext.Provider value={auth(over)}>
      <SystemInfoProvider>
        <AttentionProvider>
          <MemoryRouter initialEntries={[route]}>
            <Routes>
              <Route path={path} element={ui} />
              <Route path="*" element={<Where />} />
            </Routes>
          </MemoryRouter>
        </AttentionProvider>
      </SystemInfoProvider>
    </AuthContext.Provider>,
  )
}
