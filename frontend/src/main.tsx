import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { App } from './App'
import { AuthProvider } from './auth/AuthContext'
import { SystemInfoProvider } from './hooks/useSystemInfo'
import { registerServiceWorker } from './pwa'
import './app.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <SystemInfoProvider>
          <App />
        </SystemInfoProvider>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)

registerServiceWorker()
