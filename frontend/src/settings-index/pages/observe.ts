import type { SettingEntry } from '..'

export default [
  { label: 'Observe role', to: '/settings/observe', words: 'hub spoke fleet' },
  { label: 'Agents', to: '/settings/observe', words: 'sites push token' },
  { label: 'Keep metrics', to: '/settings/observe', words: 'retention days prometheus' },
  { label: 'Keep logs', to: '/settings/observe', words: 'retention days loki' },
] satisfies SettingEntry[]
