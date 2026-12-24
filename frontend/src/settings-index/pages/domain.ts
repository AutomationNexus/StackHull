import type { SettingEntry } from '..'

export default [
  { label: 'Domain', to: '/settings/domain#domain', words: 'hostname traefik address' },
  { label: 'Panel host', to: '/settings/domain#panel-host', words: 'address panel name' },
  { label: 'Panel hosts', to: '/settings/domain#panel-hosts', words: 'address panel extra names' },
  { label: 'Panel proxies', to: '/settings/domain#panel-proxies', words: 'trusted reverse proxy' },
  { label: 'Traefik dashboard', to: '/settings/domain#traefik-dashboard', words: 'proxy' },
  { label: 'Raw TCP routes', to: '/settings/domain#raw-tcp', words: 'port passthrough' },
  { label: 'HTTPS port', to: '/settings/domain#https-port', words: '443 router forward advanced' },
  { label: 'LAN domain', to: '/settings/domain#lan-domain', words: 'local links dashboard advanced' },
  { label: 'TCP entry points', to: '/settings/domain#tcp-entry-points', words: 'mail smtp imap ports advanced' },
  { label: 'DNS records', to: '/settings/domain#dns-records', words: 'check dns a aaaa' },
  { label: 'Edge (Traefik)', to: '/settings/domain#edge-state', words: 'repair status running proxy' },
] satisfies SettingEntry[]
