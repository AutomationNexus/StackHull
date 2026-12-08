/** Binary units, one decimal above bytes. */
export function bytes(n: number): string {
  const u = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  let i = 0
  while (n >= 1024 && i < u.length - 1) {
    n /= 1024
    i += 1
  }
  return `${i === 0 ? n : n.toFixed(1)} ${u[i]}`
}

/** Days and hours, the precision an operator reads an uptime at. */
export function duration(seconds: number): string {
  const d = Math.floor(seconds / 86400)
  const h = Math.floor((seconds % 86400) / 3600)
  return `${d}d ${h}h`
}

/** Seconds as the operator reads a downtime: "45 s", "3 min", "3 min 20 s". */
export function seconds(n: number): string {
  const m = Math.floor(n / 60)
  const s = n % 60
  return m === 0 ? `${s} s` : s === 0 ? `${m} min` : `${m} min ${s} s`
}

/** The first 12 hex digits of an image digest, as `docker images` shows it. */
export function shortDigest(digest: string): string {
  return digest.replace('sha256:', '').slice(0, 12)
}
