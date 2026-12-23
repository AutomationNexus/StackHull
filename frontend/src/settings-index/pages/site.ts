import type { SettingEntry } from '..'

export default [
  { label: 'Site id', to: '/settings/site', words: 'name host' },
  { label: 'Display name', to: '/settings/site', words: 'title' },
] satisfies SettingEntry[]
