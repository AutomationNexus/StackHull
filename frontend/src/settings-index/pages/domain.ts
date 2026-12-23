import type { SettingEntry } from '..'

export default [
  { label: 'Domain', to: '/settings/domain', words: 'hostname traefik' },
  { label: 'Certificates', to: '/settings/domain', words: "tls https let's encrypt acme challenge" },
  { label: 'Cloudflare API token', to: '/settings/domain', words: 'dns challenge' },
  { label: 'Panel hosts', to: '/settings/domain', words: 'address panel' },
  { label: 'Panel proxies', to: '/settings/domain', words: 'trusted reverse proxy' },
  { label: 'Remote access', to: '/settings/domain', words: 'edge tunnel wireguard' },
  { label: 'Raw TCP routes', to: '/settings/domain', words: 'port passthrough' },
  { label: 'Traefik dashboard', to: '/settings/domain', words: 'proxy' },
] satisfies SettingEntry[]
