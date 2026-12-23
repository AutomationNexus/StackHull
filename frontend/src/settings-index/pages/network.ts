import type { SettingEntry } from '..'

export default [
  { label: 'IPv4 subnet', to: '/settings/network', words: 'default network range' },
  { label: 'IPv6 mode', to: '/settings/network', words: 'ipv6 prefix' },
  { label: 'IPv4 publish address', to: '/settings/network', words: 'listen host port' },
  { label: 'IPv6 publish address', to: '/settings/network', words: 'listen host port' },
  { label: 'Reserved address ranges', to: '/settings/network', words: 'ipam exclude keep off' },
  { label: 'Host ports', to: '/settings/network', words: 'published conflict' },
  { label: 'Extra networks', to: '/settings/network', words: 'bridge macvlan ipvlan' },
  { label: 'Static addresses', to: '/settings/network', words: 'fixed ip' },
  { label: 'Temporary access', to: '/settings/network', words: 'grant tool' },
] satisfies SettingEntry[]
