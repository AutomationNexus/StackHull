import type { SettingEntry } from '..'

export default [
  { label: 'Session lifetime', to: '/settings/auth#session-ttl', words: 'sign out devices login hours' },
  { label: 'Idle timeout', to: '/settings/auth#session-idle', words: 'session sign out hours' },
  { label: 'Re-auth window', to: '/settings/auth#reauth-window', words: 'session password again minutes' },
  { label: 'Change password', to: '/settings/auth#change-password', words: 'sign-in' },
  { label: 'Two-factor authentication', to: '/settings/auth#two-factor', words: '2fa totp authenticator recovery codes' },
  { label: 'Allow a shell in app containers', to: '/settings/auth#shell-access', words: 'shell access terminal exec' },
] satisfies SettingEntry[]
