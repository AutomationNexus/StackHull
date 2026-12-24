/* How the panel writes a moment. `when` is the exact reading, in UTC so it is the same on every screen and in every
   test; `ago` is the short one. RelativeTime (components/ui) shows the short one and keeps the exact one at hand. */

/** A UTC stamp with minute precision; an absent one reads `never`, never a locale's guess. */
export function when(iso: string | null | undefined): string {
  if (!iso) return 'never'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC`
}

/** A moment as a short relative reading ("just now", "5 min ago", "3 h ago", "2 d ago"); unparsable input reads as nothing. */
export function ago(ts: string): string {
  const t = Date.parse(ts)
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, Math.round((Date.now() - t) / 1000))
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86_400) return `${Math.floor(s / 3600)} h ago`
  return `${Math.floor(s / 86_400)} d ago`
}
