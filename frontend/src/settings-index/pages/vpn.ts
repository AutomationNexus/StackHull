import type { SettingEntry } from '..'

export default [
  { label: 'Shared VPN', to: '/settings/vpn', words: 'gluetun wireguard tunnel provider' },
  { label: 'VPN tunnel settings', to: '/settings/vpn', words: 'server country port forwarding' },
] satisfies SettingEntry[]
