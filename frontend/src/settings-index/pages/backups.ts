import type { SettingEntry } from '..'

export default [
  { label: 'Backup time', to: '/settings/backups', words: 'daily schedule' },
  { label: 'Backup retention', to: '/settings/backups', words: 'keep sets policy' },
  { label: 'Backup encryption', to: '/settings/backups', words: 'age recovery key' },
  { label: 'Backup folder', to: '/settings/backups', words: 'target path' },
] satisfies SettingEntry[]
