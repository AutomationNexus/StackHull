import type { SettingEntry } from '..'

export default [
  { label: 'Update window', to: '/settings/updates', words: 'night time hours' },
  { label: 'Update check schedule', to: '/settings/updates', words: 'interval' },
  { label: 'Health timeout', to: '/settings/updates', words: 'rollback seconds' },
  { label: 'Notify only by default', to: '/settings/updates', words: 'automatic updates apps' },
] satisfies SettingEntry[]
