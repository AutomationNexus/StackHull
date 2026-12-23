import { useRouteError } from 'react-router'
import { Brand } from './Brand'
import { Button } from './ui/Button'

/** The whole app stopped, not one page (ErrorBoundary covers a page). The router has logged the error to the console. */
export function CrashPage() {
  const error = useRouteError()
  return (
    <main className="auth-page">
      <div className="auth-card glass">
        <Brand large />
        <h1>Something went wrong</h1>
        <p role="alert" data-tone="fail">The panel stopped. Your apps keep running. Reload to try again.</p>
        <p><code>{error instanceof Error ? error.message : String(error)}</code></p>
        <Button variant="primary" block onClick={() => window.location.reload()}>Reload</Button>
      </div>
    </main>
  )
}
