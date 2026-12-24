import type { SettingEntry } from '..'

export default [
  { label: 'Daily time', to: '/settings/backups#schedule', words: 'backup schedule' },
  { label: 'Keep daily', to: '/settings/backups#keep-daily', words: 'backup retention sets policy' },
  { label: 'Keep weekly', to: '/settings/backups#keep-weekly', words: 'backup retention sets policy' },
  { label: 'Keep monthly', to: '/settings/backups#keep-monthly', words: 'backup retention sets policy' },
  { label: "Include StackHull's own database", to: '/settings/backups#manager-db', words: 'backup manager config' },
  { label: 'Encryption', to: '/settings/backups#encryption', words: 'backup age recovery key' },
  { label: 'Backup sets', to: '/settings/backups#backup-sets', words: 'restore verify export chosen apps recovery key' },
] satisfies SettingEntry[]
