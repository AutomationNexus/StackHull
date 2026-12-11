/** Product mark + name, inline SVG only (the CSP allows no external images). The mark is one flat colour taken from
 *  the accent token, so it follows the theme; the file icons (favicon, PWA icons) carry the same values themselves.
 *  The wordmark carries `.label`: the sidebar's rail hides it visually while the text stays in the accessibility
 *  tree, and the mark stays drawn (components.css). */

// A slab over two chevrons on a 32-unit grid (glyph x 4-28, y 2-30), the same drawing as public/favicon.svg.
const SLAB = 'M16.714 2.387L27.476 8.216A1 1 0 0 1 28 9.096L28 9.904A1 1 0 0 1 27.476 10.784L16.595 16.678A1.25 1.25 0 0 1 15.405 16.678L4.524 10.784A1 1 0 0 1 4 9.904L4 9.096A1 1 0 0 1 4.524 8.216L15.286 2.387A1.5 1.5 0 0 1 16.714 2.387Z'
// The slot cut into the slab. At 20 px or less it closes up into a smudge, so only the large mark draws it.
const SLOT = 'M12.75 7.75A1.75 1.75 0 0 0 12.75 11.25H19.25A1.75 1.75 0 0 0 19.25 7.75Z'
const CHEVRONS = [
  'M6.214 13.699L14.567 18.224A3.009 3.009 0 0 0 17.433 18.224L25.786 13.699A1.5 1.5 0 0 1 28 15.018L28 16.404A1 1 0 0 1 27.476 17.284L16.595 23.178A1.25 1.25 0 0 1 15.405 23.178L4.524 17.284A1 1 0 0 1 4 16.404L4 15.018A1.5 1.5 0 0 1 6.214 13.699Z',
  'M6.214 20.199L14.567 24.724A3.009 3.009 0 0 0 17.433 24.724L25.786 20.199A1.5 1.5 0 0 1 28 21.518L28 22.904A1 1 0 0 1 27.476 23.784L16.595 29.678A1.25 1.25 0 0 1 15.405 29.678L4.524 23.784A1 1 0 0 1 4 22.904L4 21.518A1.5 1.5 0 0 1 6.214 20.199Z',
]

export function Brand({ large = false }: { large?: boolean }) {
  return (
    <span className={large ? 'brand brand-large' : 'brand'}>
      <svg className="brand-mark" viewBox="0 0 32 32" fill="var(--accent-text)" aria-hidden="true" focusable="false">
        <path d={large ? SLAB + SLOT : SLAB} />
        {CHEVRONS.map((d) => <path key={d} d={d} />)}
      </svg>
      <span className="label">StackHull</span>
    </span>
  )
}
