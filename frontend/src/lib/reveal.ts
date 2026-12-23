/**
 * Brings an element of the page into view and hands it the focus: a section that failed to save, or the setting a
 * search hit points at. Closed `<details>` around it are opened first. The first invalid control gets the focus,
 * else the element itself if it is a control, else its first control. Takes the element or its id; false when nothing
 * has this id.
 */
export function reveal(at: string | HTMLElement): boolean {
  const el = typeof at === 'string' ? document.getElementById(at) : at
  if (!el) return false
  for (let d = el.closest('details'); d; d = d.parentElement?.closest('details') ?? null) d.open = true
  const controls = 'input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])'
  const target = el.querySelector<HTMLElement>('[aria-invalid="true"]')
    ?? (el.matches(controls) ? el : el.querySelector<HTMLElement>(controls))
  target?.focus({ preventScroll: true })
  // jsdom has no scrollIntoView; the page's own scroll behaviour follows the motion setting
  el.scrollIntoView?.({ block: el.matches(controls) ? 'center' : 'start' })
  return true
}
