/* The one navigation table: the top bar, the phone menu, the tabs of an area, the settings menu and hub, the
   breadcrumb, the tab title and the command palette all read it. A page is listed once, in the area where the
   operator looks for it; its address does not have to say so (Updates and Backups live under /settings but are daily
   work, so they are in the main menu). Every entry has an icon of its own. */
import type { ComponentType, SVGProps } from 'react'
import {
  Activity, Bell, BellRing, Blocks, Box, CircleCheck, ClipboardList, Database, Download, Eye, FileText, Globe, HardDrive, HeartPulse, History,
  Import, Info, Key, LayoutDashboard, LayoutGrid, Link, List, Lock, Monitor, Network, Package, RefreshCw, Route, ScrollText, Server, Settings, ShieldCheck,
  Signpost, SlidersHorizontal, Trash2, Waypoints,
} from './components/ui/icons'

/** A vendored Lucide icon: 16 px by default, decorative unless the caller labels it. */
export type NavIcon = ComponentType<SVGProps<SVGSVGElement> & { size?: number }>

export interface NavItem {
  path: string
  label: string
  /** The main menu entry the page belongs to. */
  section: string
}

export interface NavPage {
  path: string
  label: string
  icon: NavIcon
}

/** One entry of the main menu. `path` is its first page; an area with more than one page shows them as tabs. */
export interface NavArea {
  label: string
  path: string
  icon: NavIcon
  pages: readonly NavPage[]
}

export interface SettingsPage extends NavPage {
  /** One line for the hub tile. */
  summary: string
}

export interface SettingsGroup {
  label: string
  pages: readonly SettingsPage[]
  /** Pages of the main menu that hold settings of this group too. */
  also?: readonly SettingsPage[]
}

const single = (path: string, label: string, icon: NavIcon): NavArea => ({ label, path, icon, pages: [{ path, label, icon }] })

/** The main menu, in order. Settings is last; its pages are in SETTINGS_GROUPS. */
export const MAIN_NAV: readonly NavArea[] = [
  single('/', 'Dashboard', LayoutDashboard),
  single('/attention', 'Needs attention', BellRing),
  {
    label: 'Apps', path: '/apps', icon: LayoutGrid,
    pages: [
      { path: '/apps', label: 'Installed', icon: LayoutGrid },
      { path: '/links', label: 'App links', icon: Link },
    ],
  },
  single('/store', 'Store', Box),
  single('/settings/updates', 'Updates', Download),
  single('/settings/backups', 'Backups', Database),
  {
    label: 'Activity', path: '/jobs', icon: History,
    pages: [
      { path: '/jobs', label: 'Jobs', icon: ClipboardList },
      { path: '/logs', label: 'Logs', icon: FileText },
      { path: '/audit', label: 'Audit log', icon: ScrollText },
    ],
  },
  {
    label: 'Health', path: '/system/doctor', icon: HeartPulse,
    pages: [
      { path: '/system/doctor', label: 'Doctor', icon: CircleCheck },
      { path: '/system/stats', label: 'Stats', icon: Activity },
      { path: '/system/cleanup', label: 'Cleanup', icon: Trash2 },
      { path: '/system/library-report', label: 'Library report', icon: List },
    ],
  },
  { label: 'Network', path: '/network/map', icon: Waypoints, pages: [{ path: '/network/map', label: 'Network map', icon: Waypoints }] },
  single('/settings', 'Settings', Settings),
]

export const FLEET_PATH = '/fleet'

/** The settings menu and the hub, grouped by what the operator wants to change. */
export const SETTINGS_GROUPS: readonly SettingsGroup[] = [
  {
    label: 'System',
    pages: [
      { path: '/settings/general', label: 'General', icon: SlidersHorizontal, summary: 'Time zone for all apps' },
      { path: '/settings/site', label: 'Site', icon: Info, summary: 'Name of this install' },
      { path: '/settings/storage', label: 'Storage', icon: HardDrive, summary: 'Where apps keep files' },
      { path: '/system/self-update', label: 'StackHull updates', icon: RefreshCw, summary: 'Version and update window' },
      { path: '/system/v1-import', label: 'v1 import', icon: Import, summary: 'Bring apps over from version 1' },
    ],
  },
  {
    label: 'Network',
    pages: [
      { path: '/settings/network', label: 'Networks & ports', icon: Network, summary: 'Docker networks and open ports' },
      { path: '/settings/domain', label: 'Domain', icon: Globe, summary: 'Web address of the panel and the apps' },
      { path: '/settings/certificates', label: 'Certificates', icon: Lock, summary: 'How HTTPS certificates are issued' },
      { path: '/settings/remote-access', label: 'Remote access', icon: Monitor, summary: 'Reach the panel through another site' },
      { path: '/settings/dns', label: 'DNS', icon: Signpost, summary: 'Records StackHull writes for you' },
      { path: '/settings/external-routes', label: 'External routes', icon: Route, summary: 'Send a name to another machine' },
      { path: '/settings/vpn', label: 'Shared VPN', icon: ShieldCheck, summary: 'Shared tunnel for chosen apps' },
    ],
  },
  {
    label: 'Apps',
    pages: [
      { path: '/settings/registries', label: 'Registries', icon: Package, summary: 'Sign-ins for private images' },
      { path: '/settings/app-packs', label: 'App packs', icon: Blocks, summary: 'Extra apps from other sources' },
    ],
    also: [
      { path: '/settings/updates', label: 'Update policy', icon: Download, summary: 'What installs by itself, and when' },
      { path: '/settings/backups', label: 'Backup policy', icon: Database, summary: 'Schedule, copies and encryption' },
    ],
  },
  {
    label: 'Security',
    pages: [
      { path: '/settings/auth', label: 'Sign-in & security', icon: Key, summary: 'Password, two-factor, sessions and shell' },
    ],
  },
  {
    label: 'Monitoring',
    pages: [
      { path: '/settings/notifications', label: 'Notifications', icon: Bell, summary: 'Where messages are sent' },
      { path: '/settings/observe', label: 'Observe', icon: Eye, summary: 'Figures and logs from your hosts' },
      { path: FLEET_PATH, label: 'Fleet', icon: Server, summary: 'Other hosts seen from this one' },
    ],
  },
]

const SETTINGS_PAGES = SETTINGS_GROUPS.flatMap((g) => g.pages)
const PAGES = [...MAIN_NAV.flatMap((a) => a.pages.map((p) => ({ ...p, section: a.label }))), ...SETTINGS_PAGES.map((p) => ({ ...p, section: 'Settings' }))]

/** Every page of the panel, each once: main menu order, then the settings pages. */
export const NAV: NavItem[] = PAGES.map(({ path, label, section }) => ({ path, label, section }))

/** The icon per page; complete by construction. */
export const NAV_ICONS: Record<string, NavIcon> = Object.fromEntries(PAGES.map((p) => [p.path, p.icon]))

/** The page a path belongs to: itself, or the closest page above it (`/apps/sonarr` is under `/apps`). */
export function pageOf(pathname: string): NavItem | undefined {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
  return NAV.filter((n) => n.path === path || (n.path !== '/' && path.startsWith(`${n.path}/`)))
    .sort((a, b) => b.path.length - a.path.length)[0]
}

/** The main menu entry a path belongs to; undefined for an address the panel does not know. */
export function areaOf(pathname: string): NavArea | undefined {
  const section = pageOf(pathname)?.section
  return MAIN_NAV.find((a) => a.label === section)
}

/** Whether a path is one of the settings pages (not the hub itself), which show the settings menu beside them. */
export function isSettingsPage(pathname: string): boolean {
  const page = pageOf(pathname)
  return page !== undefined && SETTINGS_PAGES.some((p) => p.path === page.path)
}
