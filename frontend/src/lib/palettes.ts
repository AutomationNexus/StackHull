/* The colour palettes the operator can pick. The colours are in styles/palettes.css; this is their order, name and
   one-line description. `palettes.test.ts` checks that the two lists and `public/theme.js` agree. */

export interface Palette {
  id: string
  name: string
  /** What it looks like, in two or three words. */
  hint: string
}

export const PALETTES = [
  { id: 'skyway', name: 'Skyway', hint: 'Blue and aqua' },
  { id: 'nebula', name: 'Nebula', hint: 'Violet and pink' },
  { id: 'harbour', name: 'Harbour', hint: 'Teal and gold' },
  { id: 'glacier', name: 'Glacier', hint: 'Icy cyan' },
  { id: 'ember', name: 'Ember', hint: 'Orange and coral' },
  { id: 'evergreen', name: 'Evergreen', hint: 'Forest and lime' },
  { id: 'rosewood', name: 'Rosewood', hint: 'Berry and rose' },
  { id: 'midnight', name: 'Midnight', hint: 'Indigo and gold' },
  { id: 'graphite', name: 'Graphite', hint: 'Silver and slate' },
] as const satisfies readonly Palette[]

export type PaletteId = (typeof PALETTES)[number]['id']

/** Used when nothing is stored, or something this version does not know. */
export const DEFAULT_PALETTE: PaletteId = 'skyway'

export function isPalette(id: string | null): id is PaletteId {
  return PALETTES.some((p) => p.id === id)
}
