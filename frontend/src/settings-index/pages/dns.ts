import type { SettingEntry } from '..'

export default [
  { label: 'DNS mode', to: '/settings/dns', words: 'cloudflare records' },
  { label: 'DNS records', to: '/settings/dns', words: 'manual zone' },
  { label: 'LAN rewrites', to: '/settings/dns', words: 'adguard local names' },
  { label: 'DNS review queue', to: '/settings/dns', words: 'changes' },
  { label: 'Import a DNS zone', to: '/settings/dns', words: 'existing records' },
] satisfies SettingEntry[]
