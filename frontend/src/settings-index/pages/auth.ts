import type { SettingEntry } from '..'

export default [
  { label: 'Change password', to: '/settings/auth', words: 'sign-in' },
  { label: 'Two-factor authentication', to: '/settings/auth', words: '2fa totp authenticator recovery codes' },
  { label: 'Sessions', to: '/settings/auth', words: 'sign out devices' },
  { label: 'Shell access', to: '/settings/auth', words: 'terminal exec containers' },
] satisfies SettingEntry[]
