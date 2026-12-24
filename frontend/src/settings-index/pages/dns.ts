import type { SettingEntry } from '..'

export default [
  { label: 'DNS mode', to: '/settings/dns', words: 'cloudflare records' },
  { label: 'DNS records', to: '/settings/dns', words: 'manual zone' },
  { label: 'DNS review queue', to: '/settings/dns', words: 'changes' },
  { label: 'Import a DNS zone', to: '/settings/dns', words: 'existing records' },
  { label: 'LAN rewrites', to: '/settings/dns#lan-rewrites', words: 'adguard local names' },
  { label: 'Record lifetime (TTL)', to: '/settings/dns#dns-ttl', words: 'cache seconds' },
  { label: 'Mail report address', to: '/settings/dns#dns-report', words: 'dmarc tls reports' },
  { label: 'Mail encryption policy (MTA-STS)', to: '/settings/dns#dns-mta-sts', words: 'enforce testing' },
  { label: 'CAA records', to: '/settings/dns#dns-caa', words: 'certificate authority' },
  { label: 'TLSA records', to: '/settings/dns#dns-tlsa', words: 'dane dnssec' },
  { label: 'Most changes in one run', to: '/settings/dns#dns-write-cap', words: 'write cap limit' },
  { label: 'Owner notes', to: '/settings/dns#dns-owner-notes', words: 'dns review rewrite restamp managed by previous tool' },
] satisfies SettingEntry[]
