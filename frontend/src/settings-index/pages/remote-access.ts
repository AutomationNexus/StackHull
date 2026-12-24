import type { SettingEntry } from '..'

export default [
  { label: 'Enable remote access', to: '/settings/remote-access#enable-remote-access', words: 'edge tunnel wireguard site' },
  { label: 'Listen address', to: '/settings/remote-access#listen-address', words: 'bind lan' },
  { label: 'Allowed edge addresses', to: '/settings/remote-access#edge-addresses', words: 'proxy trusted' },
  { label: 'Allow public addresses', to: '/settings/remote-access#allow-public-addresses', words: 'plain http' },
] satisfies SettingEntry[]
