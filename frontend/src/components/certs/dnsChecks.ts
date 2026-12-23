import { api, post, type Schemas } from '../../api/client'

type CheckRow = Schemas['CheckOut']

/** The live DNSSEC and DANE answer as check rows: a missing registrar DS and an unserved pin show here. */
export function verifyRows(v: Schemas['DnsVerify']): CheckRow[] {
  const dnssec: Record<Schemas['DnsVerify']['dnssec'], Pick<CheckRow, 'status' | 'summary' | 'hint'>> = {
    secure: { status: 'ok', summary: 'DNSSEC validates on a public resolver (live)', hint: null },
    unsigned: { status: 'warn', summary: 'DNSSEC is not active: the zone is unsigned', hint: 'enable DNSSEC in Cloudflare' },
    'ds-missing': {
      status: 'fail',
      summary: 'the zone is signed but DNSSEC does not validate: the registrar DS record is missing or stale',
      hint: 'check the DS record at your registrar',
    },
    bogus: {
      status: 'fail',
      summary: 'a validating resolver rejects the zone (bogus)',
      hint: "check the DS record and the zone's DNSKEYs",
    },
    unknown: { status: 'warn', summary: 'could not reach a public validating resolver', hint: null },
  }
  const rows: CheckRow[] = [{ id: 'dnssec', data: {}, ...dnssec[v.dnssec] }]
  const inUse = v.tlsa_records > 0 || v.current_pin_live === false || v.next_pin_live != null
  if (!inUse) return rows // no mail TLSA set is published yet: nothing to verify
  if (v.current_pin_live === false) {
    rows.push({ id: 'dns.tlsa', status: 'fail', data: {}, hint: 'publish the pin (hull dns apply) or roll the mail certificate back',
                summary: 'no published TLSA pin matches the served mail key: DANE senders refuse mail' })
  } else if (v.tlsa === 'unvalidated' || v.tlsa === 'bogus') {
    rows.push({ id: 'dns.tlsa', status: v.tlsa === 'bogus' ? 'fail' : 'warn', data: {},
                summary: 'the TLSA records are served but DNSSEC does not validate them', hint: null })
  } else if (v.next_pin_live === false) {
    rows.push({ id: 'dns.tlsa', status: 'warn', data: {}, hint: 'run hull dns apply (publish the next pin)',
                summary: 'the next rotation pin is not published: the next mail certificate renewal will hold' })
  } else {
    rows.push({ id: 'dns.tlsa', status: 'ok', data: {}, hint: null,
                summary: 'the published TLSA pins match the served mail key and the next key' })
  }
  return rows
}

/** The certificate preflight, then the live DNSSEC and DANE answer. That one is advisory: without it the preflight still shows. */
export async function runDnsChecks(): Promise<CheckRow[]> {
  const [pre, live] = await Promise.all([
    post<CheckRow[]>('/api/certs/preflight'),
    api<Schemas['DnsVerify']>('/api/dns/verify').catch(() => null),
  ])
  return live ? [...pre, ...verifyRows(live)] : pre
}
