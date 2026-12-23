import type { SettingEntry } from '..'

export default [
  { label: 'Config folder', to: '/settings/storage', words: 'root path data' },
  { label: 'Media folder', to: '/settings/storage', words: 'root path library' },
  { label: 'Categories', to: '/settings/storage', words: 'downloads' },
  { label: 'Libraries', to: '/settings/storage', words: 'media' },
  { label: 'Owner and permissions', to: '/settings/storage', words: 'ownership chown uid gid' },
  { label: 'Storage check', to: '/settings/storage', words: 'hardlinks mounts' },
  { label: 'App data sources', to: '/settings/storage', words: 'existing data import mount' },
] satisfies SettingEntry[]
