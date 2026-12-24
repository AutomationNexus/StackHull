import type { SettingEntry } from '..'

export default [
  { label: 'Certificates', to: '/settings/certificates#certificates', words: "tls https let's encrypt acme renew" },
  { label: 'Challenge', to: '/settings/certificates#challenge', words: 'http-01 dns-01 acme certificate' },
  { label: 'Email', to: '/settings/certificates#acme-email', words: "let's encrypt certificate account" },
  { label: 'Staging', to: '/settings/certificates#staging', words: "let's encrypt test certificate" },
  // the token field is there only with DNS-01 (or once a token is stored), so this points at the choice above it
  { label: 'Cloudflare API token', to: '/settings/certificates#challenge', words: 'dns challenge' },
  { label: 'App certificates', to: '/settings/certificates#app-certificates', words: 'assign named certificate' },
] satisfies SettingEntry[]
