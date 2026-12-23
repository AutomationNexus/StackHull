# Design system

The dashboard is one hand-written CSS layer over custom properties. There is no CSS framework, no utility-class generator and
no style object per component: every page and component reads tokens, and only the token files hold colour values.

| File (`frontend/src/styles/`) | What it holds |
|---|---|
| `tokens.shared.css` | the shared scale and names, vendored: change it upstream, never here |
| `tokens.css` | StackHull's own type, radius, size and motion values, and the page geometry |
| `palettes.css` | the nine palettes, dark and light |
| `fonts.css`, `base.css`, `components.css`, `blocks.css` | fonts, plain elements, shared classes, the building blocks below |
| `pages/*.css` | one file per page or area; `pages/shell.css` is the top bar, menus, tabs and settings hub |

**A registered exception.** StackHull keeps the shared token *names* but not the shared palette and scale. It has its own
palettes and its own type, radius and control sizes, because the operator can pick the colours. Everything `tokens.css` and
`palettes.css` do not set stays shared.

## Tokens

- **Surfaces and lines:** `--bg-page`, `--bg-solid` (cards), `--bg-inset` (fields), `--bg-log`, `--glass-1` to `--glass-3`,
  `--edge`, `--edge-strong`, `--shadow-1`, `--shadow-2`, `--ring`.
- **Text and accent:** `--fg`, `--fg-muted`, `--accent-text`, `--accent-fill`, `--accent-on`, `--accent-tint`, `--accent-edge`;
  `--b1` and `--b2` are the two ends of the main button.
- **Status:** `--status-ok`, `--status-warn`, `--status-fail`, `--status-info`, each with `-text` and `-tint`.
- **The deck:** the top bar, the page header and the save bar are dark in both themes. `--s1` to `--s3` are their ground,
  `--n1` and `--n2` the bright pair on it, `--n0` the text on that pair. The class `on-deck` turns the controls inside light.
- **Size and type:** `--h-ctl`, `--h-row`, `--r-*`, `--sp-*`, `--fs-*`, `--fw-*`, `--condensed` for large headings and figures.
- **Geometry:** `--shell-max`, `--shell-pad`, `--form-max`, and `--deck-h`, the height a sticky element must stay clear of.
- **Motion:** `--motion`, `--ease`.

## Palettes, dark and light

Skyway is the default: it sits on `:root`, so a missing or unknown palette name still has every colour. Another palette needs
`data-pal` on the same element as `data-theme`. Both attributes also work on an element inside the page, which is how the
picker's swatches show real colours.

The operator picks the palette, *Match device* / *Dark* / *Light* and *Calm motion* under **Colours** in the account menu. The
choice is kept in the browser (`hull.theme`, `hull.palette`, `hull.motion` in `lib/naming.ts`), not on the server.
`public/theme.js` sets it before the first paint. It is a file because the content security policy allows no inline script.

To add a palette, add it to `styles/palettes.css` (dark and light) and to `lib/palettes.ts`. `palettes.test.ts` then checks its
contrast.

## Type and fonts

Archivo Variable for the interface (weight 100 to 900, width 62 % to 125 %) and JetBrains Mono Variable for code, logs and
identifiers. Both are self-hosted in the latin slice, because the panel's CSP is `default-src 'self'`. System fonts cover other
characters.

## Contrast and motion

Text and interface colours meet WCAG 2.1 AA: 4.5:1 for text, 3:1 for large text and for marks that carry meaning. Unit tests
check the colour pairs of every palette. The Playwright and axe-core gate runs the default palette at zero violations, dark and
light, at 1440, 1024 and 390 px. `prefers-reduced-motion` and Calm motion both switch transitions and animations off.

## The shell and finding a page

`src/nav.ts` is the one table of pages. The top bar, the phone menu, the tabs of an area, the settings menu and hub, the
breadcrumb, the tab title and the command palette read it. A page is listed once, in the area where people look for it; its
address does not have to match.

- An area with more than one page shows them as tabs. A deeper page shows a breadcrumb instead.
- Below 960 px the menu is a drawer behind the menu button. `shell.css` and `shell/storage.ts` hold that width, and a test keeps
  them equal.
- `src/settings-index/pages/<page>.ts` lists the single settings of a page for the settings search and the command palette. Give
  the row an `id` and add it to the address (`/settings/general#timezone`): opening it puts the focus on that row.

## Building blocks

In `src/components/ui`, all with their states on the style guide page of the development build. Use one before writing a new one.

| Block | For |
|---|---|
| `PageHeader`, `StatusHero` | the band with the page's one `h1`; the hero when the page answers "is it all right?" |
| `Panel` | a section with a heading |
| `SettingRow` | one setting: label and help left, control right, a *Changed* mark, and a reset button only when the value differs from a known default |
| `LockedValue` | a value that can't be changed here, with the reason |
| `Input`, `Select`, `Toggle`, `ChoiceCards` | the controls; an `Input` can have a unit, show and hide, copy, and an error of its own |
| `Disclosure` | settings few people need |
| `SettingsForm`, `SaveBar`, `LeaveGuard` | saving, see below |
| `ConfirmDialog` | one question with a clear verb on the button |
| `FilterBar`, `RelativeTime` | search and filters above a list; a short time with the exact one on hover and focus |

## Saving

- One save bar per page for ordinary edits (`useSettingsForm`). It appears when something changed, counts the changes and says
  what saving does, for example that Traefik restarts.
- Several API calls run in a fixed order. When one fails, the sections before it are saved, the failed one keeps its edits, says
  why and gets the focus, and the ones after it are named as not tried. The panel never reports a full save after a partial one.
- Passwords, two-factor, encryption, tokens, and adding or removing items keep a button of their own.
- Leaving the page with unsaved edits asks first, and so does Log out. The sign-in page is the exception: an expired session
  has to reach it.
- After a save the first reload of the page's data is the truth, also where the server kept another value. A password or token
  that the server never sends back is `writeOnly`: its field is empty again once it is saved.
- A dialog whose action runs can't be closed until the outcome is known. When it goes, the focus returns to what opened it.

## Conventions

- Native elements first (button, input, select, checkbox, details, dialog). Radix Primitives only where a widget needs one.
- Inline SVG icons, 2 px strokes.
- Class names are flat kebab-case blocks (`app-card`, `settings-panel`). A page styles its own classes and does not override a
  shared one.
- Floating surfaces (menus, dialogs, the save bar) are opaque, so scrolled content never shows through.
