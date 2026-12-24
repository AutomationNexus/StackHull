import type { SettingEntry } from '..'

export default [
  { label: 'Shared VPN', to: '/settings/vpn', words: 'gluetun wireguard tunnel provider leak check' },
  { label: 'Provider', to: '/settings/vpn#vpn-provider', words: 'vpn tunnel mullvad' },
  { label: 'LAN subnets', to: '/settings/vpn#vpn-lan-subnets', words: 'vpn bypass local' },
  { label: 'Ask the VPN provider to forward a port', to: '/settings/vpn#vpn-port-forwarding', words: 'qbittorrent port forwarding' },
  { label: 'Check for leaks with your own test address', to: '/settings/vpn#vpn-target-check', words: 'vpn verify target' },
] satisfies SettingEntry[]
