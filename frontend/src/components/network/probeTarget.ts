/** Why `value` cannot be the target of the IPv6 test, by the server's own rule (net/probe_v6.py); empty is allowed. */
export function probeTargetProblem(value: string): string | undefined {
  const v = value.trim()
  if (!v) return undefined
  const [, host, port] = /^([A-Za-z0-9.-]{1,253}):(\d{1,5})$/.exec(v) ?? []
  if (host === undefined) return 'Enter a host name and a port, like example.com:443.'
  if (Number(port) < 1 || Number(port) > 65535) return 'The port is a number from 1 to 65535.'
  // a last part that is a number, also a hexadecimal one, makes the whole name an IPv4 address
  const last = host.replace(/\.$/, '').split('.').at(-1) ?? ''
  if (/^(\d*|0[xX][0-9a-fA-F]*)$/.test(last)) return 'Enter a host name, not an IPv4 address: the test needs IPv6.'
  return undefined
}
