import type { SettingEntry } from '..'

export default [
  { label: 'Site id', to: '/settings/site#site-id', words: 'name host' },
  { label: 'Display name', to: '/settings/site#site-name', words: 'title' },
] satisfies SettingEntry[]
