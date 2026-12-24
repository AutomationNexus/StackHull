import type { SettingEntry } from '..'

// The Role choice decides which of these are on the page, so the ones that may be missing point at it.
export default [
  { label: 'Role', to: '/settings/observe#observe-role', words: 'observe hub spoke standalone fleet federation' },
  { label: 'Hub URL', to: '/settings/observe#observe-role', words: 'observe spoke push' },
  { label: 'Push logs as well as metrics', to: '/settings/observe#observe-role', words: 'observe spoke loki' },
  { label: 'Agents', to: '/settings/observe#observe-role', words: 'observe sites push token' },
  { label: 'Ingest host names', to: '/settings/observe#observe-role', words: 'observe hub domain push' },
  { label: 'Silent after', to: '/settings/observe#observe-role', words: 'observe hub agent alert seconds' },
  { label: 'Keep metrics (days)', to: '/settings/observe#observe-retention-metrics', words: 'observe retention prometheus' },
  { label: 'Keep logs (days)', to: '/settings/observe#observe-retention-logs', words: 'observe retention loki' },
  { label: 'Old 1.x credentials', to: '/settings/observe#observe-legacy', words: 'purge delete legacy upgrade' },
] satisfies SettingEntry[]
