# Design system

The dashboard is one hand-written CSS layer over three token tiers. There is no CSS framework,
no utility-class generator, and no per-component style object: every page and component reads
custom properties declared in `frontend/src/styles/tokens.shared.css` (primitives and semantics)
and `frontend/src/styles/tokens.css` (this dashboard's own shell geometry).

## Token tiers

1. **Primitive** — raw scales: type (`--fs-*`, `--fw-*`), space (`--sp-*`), radius (`--r-*`),
   control metrics (`--h-row`, `--h-ctl`), line length (`--content-max`, `--tile-min`) and motion
   (`--motion`).
2. **Semantic** — named by role, not colour: `--bg-page`, `--bg-solid`, `--bg-inset`,
   `--fg`, `--fg-muted`, `--edge`, `--edge-strong`, the `--glass-*` levels, `--shadow-*`,
   the `--status-*` family and the accent (`--accent-text`, `--accent-fill`, `--accent-on`,
   `--accent-tint`, `--accent-edge`). Every colour has a value in both themes.
3. **Component** — layout-only values the shell owns (`--topbar-h`, `--sidebar-w`, `--rail-w`).
   A component never redefines a primitive or semantic token; it composes them.

## Themes

Dark is the default (`:root` and `[data-theme="dark"]`). `[data-theme="light"]` overrides every
colour. The palette is **Glacier**: a cool slate background with a cyan accent. Nothing hard-codes
a hex value outside the token files.

## Type and fonts

Inter Variable for UI text and JetBrains Mono Variable for code, logs and identifiers. Both are
self-hosted from the package's latin slice (`@fontsource-variable/*`) because the panel's CSP is
`default-src 'self'`: no font CDN is allowed. The system stacks after the first two entries cover
non-latin characters.

## Contrast and motion

Every text and UI colour pair meets WCAG 2.1 AA (4.5:1 for body text, 3:1 for large text and
non-text UI) in both themes. The Playwright + axe-core gate runs at zero violations on the
WCAG 2.1 AA tag set, both themes, at 1440, 1024 and 390 px; a hover contrast probe covers the
primary control's hover state. `prefers-reduced-motion` is honoured globally: `--motion` becomes
`0s` and transitions and animations are disabled.

## Conventions

- Native elements first (button, input, select, checkbox, dialog) with Radix Primitives used only
  where a widget genuinely needs one.
- Inline SVG icons, 2 px strokes.
- One fixed glass level for floating chrome; level 3 is opaque so scrolled content never shows
  through.
- Class names are flat kebab-case blocks (`app-card`, `settings-panel`); layout reserves the rail
  and sidebar widths above.
