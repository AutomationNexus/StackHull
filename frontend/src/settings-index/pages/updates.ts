import type { SettingEntry } from '..'

export default [
  { label: 'Check schedule', to: '/settings/updates#schedule', words: 'update interval' },
  { label: 'Update window', to: '/settings/updates#window', words: 'night time hours' },
  { label: 'Health timeout', to: '/settings/updates#health-timeout', words: 'rollback seconds' },
  { label: 'Notify only by default', to: '/settings/updates#notify-only', words: 'automatic updates apps' },
] satisfies SettingEntry[]
