import { useState } from 'react'
import { UNREACHABLE } from '../api/client'
import { useAuth } from '../auth/context'
import { Brand } from './Brand'
import { useTheme } from './shell/useTheme'
import { Button } from './ui/Button'

/**
 * The page a visitor sees while the session probe gets no answer from the API: the daemon is down or
 * restarting, or a proxy in front of it failed. It sits outside the shell (there is no session to show),
 * offers a Retry that probes again, and never shows the sign-in form: that is for a genuine 401 only.
 */
export function ServerUnreachable() {
  const { refresh } = useAuth()
  const [busy, setBusy] = useState(false)
  const [again, setAgain] = useState(false)
  useTheme() // outside the shell, so it applies the stored theme itself, like the login page

  async function retry() {
    setBusy(true)
    setAgain(false)
    try {
      await refresh()
    } finally {
      // a successful probe replaces this page; if it is still here, the server is still silent
      setBusy(false)
      setAgain(true)
    }
  }

  return (
    <main className="auth-page">
      <div className="auth-card glass">
        <Brand large />
        <h1>{UNREACHABLE}</h1>
        <p className="lead muted">StackHull did not answer. It may be restarting, or the connection to it was lost.</p>
        {again && !busy && <p role="alert">Still no answer from the server.</p>}
        <Button variant="primary" block busy={busy} onClick={() => void retry()}>Retry</Button>
      </div>
    </main>
  )
}
