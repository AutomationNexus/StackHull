import type { SettingEntry } from '..'

export default [
  { label: 'IPv4 subnet', to: '/settings/network#ipv4-subnet', words: 'default network range' },
  { label: 'IPv6 subnet', to: '/settings/network#ipv6-subnet', words: 'default network range prefix' },
  { label: 'IPv6 mode', to: '/settings/network#ipv6-mode', words: 'ipv6 prefix nat66 ula routed' },
  { label: 'IPv4 publish address', to: '/settings/network#ipv4-publish-address', words: 'listen host port bind' },
  { label: 'IPv6 publish address', to: '/settings/network#ipv6-publish-address', words: 'listen host port bind' },
  { label: 'Keep StackHull off these ranges', to: '/settings/network#excluded-ranges', words: 'reserved address ranges ipam exclude' },
  { label: 'Private IPv6 pool', to: '/settings/network#ula-pool', words: 'ula fd00 advanced' },
  { label: 'IPv6 test target', to: '/settings/network#probe-target', words: 'probe check advanced' },
  { label: 'Host ports', to: '/settings/network#host-ports', words: 'published conflict' },
  { label: 'Check a port', to: '/settings/network#check-a-port', words: 'free port in use conflict' },
  { label: 'Extra networks', to: '/settings/network#extra-networks', words: 'new network bridge macvlan ipvlan' },
  { label: 'Static addresses', to: '/settings/network#static-addresses', words: 'fixed ip' },
  { label: 'Temporary access', to: '/settings/network#temporary-access', words: 'grant tool' },
  { label: 'Network checks', to: '/settings/network#network-checks', words: 'doctor test' },
  { label: 'IPv4 gateway', to: '/settings/network#ipv4-gateway', words: 'default network' },
  { label: 'IPv6 gateway', to: '/settings/network#ipv6-gateway', words: 'default network' },
] satisfies SettingEntry[]
