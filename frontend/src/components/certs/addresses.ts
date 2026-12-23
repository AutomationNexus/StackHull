import { fieldErrors } from '../../pages/apps/fields/model'

/** A typed entry, normalised, or why it cannot be used. */
export type Checked = { value: string } | { error: string }

const OCTET = '(?:25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)'
export const IPV4 = new RegExp(`^${OCTET}(?:\\.${OCTET}){3}$`)

/** A unicast IPv4 address a peer could connect from: not loopback, `0.0.0.0/8`, multicast or reserved. */
export function checkUnicastV4(raw: string): Checked {
  const value = raw.trim()
  if (!IPV4.test(value)) return { error: 'Enter an IPv4 address such as 192.168.1.20.' }
  const first = Number(value.split('.')[0])
  if (first === 0 || first === 127 || first >= 224) {
    return { error: 'Use a unicast address: not loopback, 0.0.0.0/8, multicast or reserved.' }
  }
  return { value }
}

// The API's own host name rule: at most 253 characters, labels of 1-63 letters, digits and inner hyphens.
const HOSTNAME = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/

/** A fully qualified host name, lower-cased and without a trailing dot, as the API stores it. */
export function checkHost(raw: string): Checked {
  const value = raw.trim().toLowerCase().replace(/\.$/, '')
  if (!value.includes('.') || !HOSTNAME.test(value)) {
    return { error: 'Enter a fully qualified host name such as panel.example.com.' }
  }
  return { value }
}

/** The API's messages for a refused save, without pydantic's `Value error, ` prefix; empty when it sent none. */
export function refusals(failure: unknown): string[] {
  const all = Object.values(fieldErrors(failure)).flat().map((m) => m.replace(/^Value error, /, ''))
  return [...new Set(all)]
}
