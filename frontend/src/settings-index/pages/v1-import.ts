import type { SettingEntry } from '..'

export default [
  { label: 'Import from v1', to: '/system/v1-import', words: 'migration takeover' },
  { label: 'Dry-run reports', to: '/system/v1-import#dry-run-reports', words: 'migration v1 import choose apply' },
] satisfies SettingEntry[]
