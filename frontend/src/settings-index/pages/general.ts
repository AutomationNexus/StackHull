import type { SettingEntry } from '..'

export default [
  { label: 'Time zone', to: '/settings/general', words: 'clock tz region' },
  { label: 'Install defaults', to: '/settings/general', words: 'user id group id umask network' },
] satisfies SettingEntry[]
