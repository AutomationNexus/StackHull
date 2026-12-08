/* App shell (WP-52): the WP-51a layout — `.app` grid, the collapsible sidebar, the topbar and the page
   column. The rail default comes from the viewport, the operator's choice persists, and the theme is
   owned here so the topbar's switch and the root `data-theme` never disagree. */
import { useState } from 'react'
import { Outlet } from 'react-router'
import { useAuth } from '../auth/context'
import { AttentionProvider } from '../hooks/useAttention'
import { CommandPalette } from './CommandPalette'
import { Sidebar } from './shell/Sidebar'
import { Topbar } from './shell/Topbar'
import { prefersRail, readRail, writeRail } from './shell/storage'
import { useTheme } from './shell/useTheme'

export function AppShell() {
  const { username, logout } = useAuth()
  const theme = useTheme()
  const [rail, setRail] = useState(() => readRail() ?? prefersRail())
  const [palette, setPalette] = useState(false)

  function toggleRail() {
    writeRail(!rail) // the operator's choice wins over the viewport from now on
    setRail(!rail)
  }

  // The attention provider lives here, inside the authed shell, so `/login` and `/setup` never poll it and the
  // sidebar badge, the dashboard panel and the `/attention` page all read one answer (WP-333).
  return (
    <AttentionProvider>
      <div className="app" data-nav={rail ? 'rail' : 'full'}>
        <Sidebar rail={rail} onToggleRail={toggleRail} />
        <div className="app-main">
          <Topbar username={username} onLogout={() => void logout()} theme={theme}
            onOpenPalette={() => setPalette(true)} />
          {/* `.content` until the page bodies convert (WP-53b onward): the unconverted pages rely on its
              list and form rules, and its padding and max width match `.page`. */}
          <main className="content">
            <Outlet />
          </main>
        </div>
        <CommandPalette open={palette} onOpen={() => setPalette(true)} onClose={() => setPalette(false)} />
      </div>
    </AttentionProvider>
  )
}
