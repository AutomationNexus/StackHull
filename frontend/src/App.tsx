import { lazy, Suspense } from 'react'
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { loginUrl } from './api/client'
import { useAuth } from './auth/context'
import { AppShell } from './components/AppShell'
import { ErrorBoundary } from './components/ErrorBoundary'
import { Redirect } from './components/Redirect'
import { PageFallback } from './components/PageFallback'
import { ServerUnreachable } from './components/ServerUnreachable'
import { lazyPage } from './lib/lazyPage'
import { useRouteTitle } from './lib/routeTitle'
import { Login } from './pages/Login'
import { NotFound } from './pages/NotFound'

// Every routed page except Login is its own chunk, fetched when its route is first visited. Login stays
// in the entry chunk: it is where an anonymous visitor lands, so it needs no extra round trip for code.
const Dashboard = lazyPage(() => import('./pages/Dashboard'), 'Dashboard')
const Attention = lazyPage(() => import('./pages/Attention'), 'Attention')
const Fleet = lazyPage(() => import('./pages/Fleet'), 'Fleet')
const Wizard = lazyPage(() => import('./pages/setup/Wizard'), 'Wizard')
const InstalledApps = lazyPage(() => import('./pages/apps/InstalledApps'), 'InstalledApps')
const AppDetail = lazyPage(() => import('./pages/apps/AppDetail'), 'AppDetail')
const SettingsHub = lazyPage(() => import('./pages/settings/Hub'), 'Hub')
const Auth = lazyPage(() => import('./pages/settings/Auth'), 'Auth')
const Site = lazyPage(() => import('./pages/settings/Site'), 'Site')
const Observe = lazyPage(() => import('./pages/settings/Observe'), 'Observe')
const Domain = lazyPage(() => import('./pages/settings/Domain'), 'Domain')
const Certificates = lazyPage(() => import('./pages/settings/Certificates'), 'Certificates')
const RemoteAccessPage = lazyPage(() => import('./pages/settings/RemoteAccessPage'), 'RemoteAccessPage')
const Dns = lazyPage(() => import('./pages/settings/Dns'), 'Dns')
const ExternalRoutes = lazyPage(() => import('./pages/settings/ExternalRoutes'), 'ExternalRoutes')
const General = lazyPage(() => import('./pages/settings/General'), 'General')
const Network = lazyPage(() => import('./pages/settings/Network'), 'Network')
const NetworkMap = lazyPage(() => import('./pages/network/NetworkMap'), 'NetworkMap')
const Notifications = lazyPage(() => import('./pages/settings/Notifications'), 'Notifications')
const Storage = lazyPage(() => import('./pages/settings/Storage'), 'Storage')
const Updates = lazyPage(() => import('./pages/settings/Updates'), 'Updates')
const Backups = lazyPage(() => import('./pages/settings/Backups'), 'Backups')
const Registries = lazyPage(() => import('./pages/settings/Registries'), 'Registries')
const AppPacks = lazyPage(() => import('./pages/settings/AppPacks'), 'AppPacks')
const SharedVpn = lazyPage(() => import('./pages/settings/SharedVpn'), 'SharedVpn')
const Connections = lazyPage(() => import('./pages/system/Connections'), 'Connections')
const Stats = lazyPage(() => import('./pages/system/Stats'), 'Stats')
const Cleanup = lazyPage(() => import('./pages/system/Cleanup'), 'Cleanup')
const LibraryReport = lazyPage(() => import('./pages/system/LibraryReport'), 'LibraryReport')
const Doctor = lazyPage(() => import('./pages/system/Doctor'), 'Doctor')
const SelfUpdate = lazyPage(() => import('./pages/system/SelfUpdate'), 'SelfUpdate')
const Migration = lazyPage(() => import('./pages/system/Migration'), 'Migration')
const Activity = lazyPage(() => import('./pages/Activity'), 'Activity')
const JobDetail = lazyPage(() => import('./pages/JobDetail'), 'JobDetail')
const Jobs = lazyPage(() => import('./pages/Jobs'), 'Jobs')
const Logs = lazyPage(() => import('./pages/Logs'), 'Logs')
const Store = lazyPage(() => import('./pages/store/Store'), 'Store')
const CustomAppForm = lazyPage(() => import('./pages/store/CustomAppForm'), 'CustomAppForm')

// Dev-only style guide: Vite drops this branch and its chunk from the production build.
const StyleGuide = import.meta.env.DEV ? lazy(() => import('./dev/StyleGuide')) : () => null

function RequireAuth() {
  const { status, error } = useAuth()
  const loc = useLocation()
  if (status === 'loading') return <p className="loading">Loading...</p>
  if (status === 'setup') return <Navigate to="/setup" replace />
  if (status === 'error') return <ServerUnreachable problem={error} />
  if (status === 'unreachable') return <ServerUnreachable />
  if (status === 'anon') return <Navigate to={loginUrl(loc.pathname + loc.search, loc.hash)} replace />
  return <AppShell />
}

/** The routed page, inside the shell: a page that throws keeps the nav alive, and a new path resets it. The
    Suspense is inside the boundary, so a chunk that fails to load reaches it (the Reload prompt) instead of
    leaving the fallback up for ever. */
function PageBoundary() {
  const { pathname } = useLocation()
  return <ErrorBoundary key={pathname}><Suspense fallback={<PageFallback />}><Outlet /></Suspense></ErrorBoundary>
}

export function App() {
  useRouteTitle() // every route, inside the shell or not, carries the product name in the tab title
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      {/* No shell here, so its own boundary: a wizard chunk that fails to load must not blank the page. */}
      <Route path="/setup" element={<ErrorBoundary><Suspense fallback={<PageFallback />}><Wizard /></Suspense></ErrorBoundary>} />
      {import.meta.env.DEV ? <Route path="/__styleguide" element={<Suspense fallback={null}><StyleGuide /></Suspense>} /> : null}
      <Route element={<RequireAuth />}>
        <Route element={<PageBoundary />}>
          <Route index element={<Dashboard />} />
          <Route path="attention" element={<Attention />} />
          <Route path="fleet" element={<Fleet />} />
          <Route path="store" element={<Store />} />
          <Route path="store/custom/:id" element={<CustomAppForm />} />
          <Route path="settings" element={<SettingsHub />} />
          <Route path="settings/general" element={<General />} />
          <Route path="settings/storage" element={<Storage />} />
          <Route path="settings/network" element={<Network />} />
          <Route path="network/map" element={<NetworkMap />} />
          <Route path="settings/vpn" element={<SharedVpn />} />
          <Route path="settings/domain" element={<Domain />} />
          <Route path="settings/certificates" element={<Certificates />} />
          <Route path="settings/remote-access" element={<RemoteAccessPage />} />
          <Route path="settings/dns" element={<Dns />} />
          <Route path="settings/external-routes" element={<ExternalRoutes />} />
          <Route path="settings/notifications" element={<Notifications />} />
          <Route path="settings/auth" element={<Auth />} />
          <Route path="settings/site" element={<Site />} />
          <Route path="settings/observe" element={<Observe />} />
          <Route path="settings/updates" element={<Updates />} />
          <Route path="settings/backups" element={<Backups />} />
          <Route path="settings/registries" element={<Registries />} />
          <Route path="settings/app-packs" element={<AppPacks />} />
          <Route path="links" element={<Connections />} />
          <Route path="system/stats" element={<Stats />} />
          <Route path="system/cleanup" element={<Cleanup />} />
          <Route path="system/library-report" element={<LibraryReport />} />
          <Route path="system/doctor" element={<Doctor />} />
          <Route path="system/self-update" element={<SelfUpdate />} />
          <Route path="system/v1-import" element={<Migration />} />
          <Route path="audit" element={<Activity />} />
          <Route path="jobs" element={<Jobs />} />
          <Route path="jobs/:id" element={<JobDetail />} />
          <Route path="logs" element={<Logs />} />
          <Route path="apps" element={<InstalledApps />} />
          <Route path="apps/:id" element={<AppDetail />} />
          {/* Renames: old addresses redirect, keeping query string and hash, inside auth. */}
          <Route path="system/connections" element={<Redirect to="/links" />} />
          <Route path="system/migration" element={<Redirect to="/system/v1-import" />} />
          <Route path="activity" element={<Redirect to="/audit" />} />
          {/* Federation became push observability: its settings page is Observe now (role, agents and tokens). */}
          <Route path="settings/federation" element={<Redirect to="/settings/observe" />} />
          {/* Last, and inside the gate and the shell: an unknown address keeps the nav, and a visitor without a
              session signs in first, like on any other address. */}
          <Route path="*" element={<NotFound />} />
        </Route>
      </Route>
    </Routes>
  )
}
