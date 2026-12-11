import { PRODUCT_NAME } from '../lib/brand'

/** Product mark + name on the WP-51a design: the Glacier accent gradient, inline SVG only (the CSP
 *  allows no external images). The wordmark carries `.label`, so the sidebar's rail hides it visually
 *  while the text stays in the accessibility tree. */
export function Brand({ large = false }: { large?: boolean }) {
  return (
    <span className={large ? 'brand brand-large' : 'brand'}>
      <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true">
        <defs>
          <linearGradient id="brand-g" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="var(--accent-text)" />
            <stop offset="1" stopColor="var(--accent-fill)" />
          </linearGradient>
        </defs>
        <rect width="32" height="32" rx="9" fill="url(#brand-g)" />
        <circle cx="16" cy="16.5" r="6" fill="none" stroke="#fff" strokeWidth="2.2" />
        <circle cx="16" cy="7" r="2.3" fill="#fff" />
        <circle cx="24.5" cy="21.5" r="2.3" fill="#fff" />
        <circle cx="7.5" cy="21.5" r="2.3" fill="#fff" />
      </svg>
      <span className="label">{PRODUCT_NAME}</span>
    </span>
  )
}
