import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { App } from './App'
import { AuthProvider } from './auth/AuthContext'
import { CrashPage } from './components/CrashPage'
import { SystemInfoProvider } from './hooks/useSystemInfo'
import { registerServiceWorker } from './pwa'
import './app.css'

// One catch-all route around the app: App.tsx keeps the route table. The data router is what lets a page with
// unsaved edits hold a navigation back (components/ui/LeaveGuard.tsx); no loader or action is used.
const router = createBrowserRouter([{
  path: '*',
  errorElement: <CrashPage />,
  element: (
    <AuthProvider>
      <SystemInfoProvider>
        <App />
      </SystemInfoProvider>
    </AuthProvider>
  ),
}])

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
)

registerServiceWorker()
