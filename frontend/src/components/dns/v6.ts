/** IPv6 helpers for the manual-row preview: the host's /64 plus an interface id such as `::10`. */

function groups(addr: string): number[] | null {
  const a = addr.trim().toLowerCase()
  if (!a || a.includes(':::') || (a.match(/::/g) ?? []).length > 1 || !/^[0-9a-f:]+$/.test(a)) return null
  const [head, tail] = a.split('::')
  const h = head ? head.split(':') : []
  const t = tail === undefined ? [] : tail ? tail.split(':') : []
  const missing = 8 - h.length - t.length
  if (tail === undefined ? missing !== 0 : missing < 1) return null
  const all = [...h, ...Array<string>(tail === undefined ? 0 : missing).fill('0'), ...t]
  if (all.some((g) => !/^[0-9a-f]{1,4}$/.test(g))) return null
  return all.map((g) => parseInt(g, 16))
}

function compress(g: number[]): string {
  let best = -1
  let bestLen = 0
  for (let i = 0; i < 8; ) {
    if (g[i] !== 0) { i++; continue }
    let j = i
    while (j < 8 && g[j] === 0) j++
    if (j - i > bestLen) { best = i; bestLen = j - i }
    i = j
  }
  const hex = g.map((x) => x.toString(16))
  if (bestLen < 2) return hex.join(':')
  return `${hex.slice(0, best).join(':')}::${hex.slice(best + bestLen).join(':')}`
}

/** The /64 of a host address, e.g. `2001:db8:1:2::/64`; null when the address is not IPv6. */
export function prefix64(host: string | null | undefined): string | null {
  const g = host ? groups(host) : null
  return g ? `${compress([...g.slice(0, 4), 0, 0, 0, 0])}/64` : null
}

/** The address a suffix gives under the host's /64, or null while either side is not valid. */
export function fromSuffix(host: string | null | undefined, suffix: string): string | null {
  const h = host ? groups(host) : null
  const s = suffix.trim().startsWith('::') ? groups(suffix) : null
  if (!h || !s) return null
  return compress([...h.slice(0, 4), ...s.slice(4)])
}
