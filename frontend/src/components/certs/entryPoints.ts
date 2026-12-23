/** One extra TCP port Traefik listens on, as typed. */
export interface EntryPoint { name: string; port: string }

/** Names Traefik and StackHull use themselves, and the port of Traefik's own health check. */
const RESERVED = ['ping', 'web', 'websecure']
const PING_PORT = 8082

export const entryPointsOf = (map: Record<string, number> | undefined): EntryPoint[] =>
  Object.entries(map ?? {}).map(([name, port]) => ({ name, port: String(port) }))

export const entryPointMap = (rows: EntryPoint[]): Record<string, number> =>
  Object.fromEntries(rows.map((r) => [r.name.trim(), Number(r.port)]))

/** A port as the API takes it, or null. */
export function portOf(text: string): number | null {
  const t = text.trim()
  const n = Number(t)
  return /^\d+$/.test(t) && n >= 1 && n <= 65535 ? n : null
}

/** The first thing wrong with the list, in words; the API checks all of it again. */
export function entryPointProblem(rows: EntryPoint[], web: { http: number; https: string }): string | undefined {
  const names = new Set<string>()
  const ports = new Set<number>()
  for (const r of rows) {
    const name = r.name.trim()
    const port = portOf(r.port)
    if (!/^[a-z][a-z0-9-]{0,31}$/.test(name)) return 'A name starts with a lower-case letter, then letters, digits and dashes, at most 32.'
    if (RESERVED.includes(name)) return `The name ${name} is used by Traefik itself.`
    if (names.has(name)) return `The name ${name} is in the list twice.`
    if (port === null) return `Enter a port from 1 to 65535 for ${name}.`
    if (port === PING_PORT || port === web.http || port === Number(web.https)) return `Port ${port} is used by the edge itself.`
    if (ports.has(port)) return `Port ${port} is in the list twice.`
    names.add(name)
    ports.add(port)
  }
  return undefined
}
