/* Topbar: the floating bar at the top of every page. The brand and the main menu on a wide window, the menu button
   on a narrow one; then search, the running jobs, recent events, the theme switch and the account menu. The jobs
   figure comes from `GET /api/system/info` (polled by `useSystemInfo`). */
import { useState } from 'react'
import { Link } from 'react-router'
import { useAuth } from '../../auth/context'
import { useSystemInfo } from '../../hooks/useSystemInfo'
import { unsavedMessage } from '../../lib/unsaved'
import { Brand } from '../Brand'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { closeModalTo } from '../useModal'
import { ClipboardList, History, Key, LogOut, Menu, Moon, Palette, RefreshCw, Search, Sun } from '../ui/icons'
import { ColoursDialog } from './ColoursDialog'
import { useAttentionCount } from '../../hooks/useAttentionCount'
import { MainMenu } from './MainMenu'
import { Popover } from './Popover'
import { RecentEvents } from './RecentEvents'
import type { ThemeControl } from './useTheme'

export const MENU_BUTTON = 'menu-button'

export function Topbar({ look, fleet, menuOpen, onOpenMenu, onOpenPalette }: {
  look: ThemeControl
  /** This host is a fleet hub: Fleet is in the main menu. */
  fleet: boolean
  menuOpen: boolean
  onOpenMenu: () => void
  onOpenPalette: () => void
}) {
  const { username, hostName, logout } = useAuth()
  const { data } = useSystemInfo()
  const [colours, setColours] = useState(false)
  const [losing, setLosing] = useState<string>() // the question before a log-out that would drop edits
  const count = useAttentionCount()

  const running = data?.jobs_running ?? 0
  const interrupted = data?.jobs_interrupted ?? 0

  const jobs = `Jobs: ${running} running${interrupted ? `, ${interrupted} interrupted` : ''}`

  function leave(close: () => void) {
    const message = unsavedMessage()
    if (!message) return void logout()
    close()
    setLosing(message)
  }

  return (
    <header className="deck">
      <Button variant="ghost" className="btn-icon menu-button" id={MENU_BUTTON} onClick={onOpenMenu} title="Menu"
        aria-label={count ? `Menu, ${count} need attention` : 'Menu'} aria-expanded={menuOpen}
        aria-controls={menuOpen ? 'menu-drawer' : undefined} aria-haspopup="dialog"
        icon={<><Menu />{count && <span className="nav-badge" aria-hidden="true">{count}</span>}</>} />
      <Brand />
      <MainMenu fleet={fleet} />
      <div className="deck-actions">
        <Button variant="ghost" className="btn-icon" aria-label="Search or jump to" title="Search or jump to (Ctrl K)"
          aria-keyshortcuts="Control+K Meta+K" onClick={onOpenPalette} icon={<Search />} />

        <Link to="/jobs" className="jobs" title={jobs} aria-label={jobs}>
          {running > 0 ? <RefreshCw className="spin" /> : <ClipboardList />}
          {running > 0 && <span>{running} running</span>}
          {interrupted > 0 && <span className="jobs-stopped" aria-hidden="true">{interrupted} interrupted</span>}
        </Link>

        <Popover id="recent-events" label="Recent events" icon={<History />}>
          {(close) => <RecentEvents onNavigate={close} />}
        </Popover>

        <Button variant="ghost" className="btn-icon" aria-label="Switch theme" title="Switch theme" onClick={look.toggle}
          icon={look.theme === 'dark' ? <Sun /> : <Moon />} />

        <Popover id="account" label="Account" name={username ? `Account: ${username}` : 'Account'}
          icon={<span className="avatar" aria-hidden="true">{username?.[0] ?? '?'}</span>}>
          {(close) => (
            <>
              <p className="account-who"><strong>{username}</strong>{hostName && <span className="muted">Signed in on {hostName}</span>}</p>
              <ul className="account-menu">
                <li><button type="button" onClick={() => { close(); setColours(true) }}><Palette />Colours</button></li>
                <li><Link to="/settings/auth" onClick={close}><Key />Password and sign-in</Link></li>
                <li><button type="button" onClick={() => leave(close)}><LogOut />Log out</button></li>
              </ul>
            </>
          )}
        </Popover>
      </div>
      {colours && (
        <ColoursDialog look={look} onClose={() => closeModalTo('account-button', () => setColours(false))} />
      )}
      {losing && (
        <ConfirmDialog title="Log out without saving?" confirmLabel="Discard and log out" cancelLabel="Stay here"
          onConfirm={logout} onCancel={() => closeModalTo('account-button', () => setLosing(undefined))}>
          {losing}
        </ConfirmDialog>
      )}
    </header>
  )
}
