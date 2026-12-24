import type { SettingEntry } from '..'

export default [
  { label: 'StackHull version', to: '/system/self-update', words: 'self-update upgrade release notes' },
  { label: 'Automatic updates of StackHull', to: '/system/self-update', words: 'self-update auto' },
  { label: 'Roll back StackHull', to: '/system/self-update', words: 'previous version' },
  { label: 'Choose a specific version', to: '/system/self-update#specific-version', words: 'stackhull release self-update' },
] satisfies SettingEntry[]
