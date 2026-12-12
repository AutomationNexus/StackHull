/* A small PNG reader for tests that look at pixels (node's zlib is the only dependency): 8-bit, non-interlaced
   RGB, RGBA or palette images, returned as RGBA. Enough for the icon files in public/; anything else throws. */
import { inflateSync } from 'node:zlib'

const SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])

export interface Png {
  width: number
  height: number
  /** Length width * height * 4, row by row. */
  rgba: Uint8Array
  /** The pixel at (x, y) as [r, g, b, a]. */
  at: (x: number, y: number) => [number, number, number, number]
}

function paeth(a: number, b: number, c: number): number {
  const p = a + b - c
  const pa = Math.abs(p - a)
  const pb = Math.abs(p - b)
  const pc = Math.abs(p - c)
  if (pa <= pb && pa <= pc) return a
  return pb <= pc ? b : c
}

export function decodePng(png: Buffer): Png {
  if (!png.subarray(0, 8).equals(SIGNATURE)) throw new Error('not a PNG')
  let width = 0
  let height = 0
  let depth = 0
  let colour = -1
  let interlace = 0
  let palette = Buffer.alloc(0)
  let trns = Buffer.alloc(0)
  const idat: Buffer[] = []
  for (let pos = 8; pos < png.length;) {
    const length = png.readUInt32BE(pos)
    const type = png.toString('latin1', pos + 4, pos + 8)
    const body = png.subarray(pos + 8, pos + 8 + length)
    if (type === 'IHDR') {
      width = body.readUInt32BE(0)
      height = body.readUInt32BE(4)
      depth = body[8]
      colour = body[9]
      interlace = body[12]
    } else if (type === 'PLTE') palette = Buffer.from(body)
    else if (type === 'tRNS') trns = Buffer.from(body)
    else if (type === 'IDAT') idat.push(Buffer.from(body))
    else if (type === 'IEND') break
    pos += 12 + length
  }
  if (depth !== 8 || interlace !== 0 || ![2, 3, 6].includes(colour)) {
    throw new Error(`unsupported PNG (depth ${depth}, colour type ${colour}, interlace ${interlace})`)
  }
  const bpp = colour === 6 ? 4 : colour === 2 ? 3 : 1
  const stride = width * bpp
  const raw = inflateSync(Buffer.concat(idat))
  const pixels = Buffer.alloc(stride * height)
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)]
    const line = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1))
    for (let i = 0; i < stride; i++) {
      const left = i >= bpp ? pixels[y * stride + i - bpp] : 0
      const up = y > 0 ? pixels[(y - 1) * stride + i] : 0
      const upLeft = y > 0 && i >= bpp ? pixels[(y - 1) * stride + i - bpp] : 0
      const predicted = [0, left, up, (left + up) >> 1, paeth(left, up, upLeft)][filter]
      if (predicted === undefined) throw new Error(`bad PNG filter ${filter}`)
      pixels[y * stride + i] = (line[i] + predicted) & 0xff
    }
  }
  const rgba = new Uint8Array(width * height * 4)
  for (let p = 0; p < width * height; p++) {
    if (colour === 6) rgba.set(pixels.subarray(p * 4, p * 4 + 4), p * 4)
    else if (colour === 2) rgba.set([pixels[p * 3], pixels[p * 3 + 1], pixels[p * 3 + 2], 255], p * 4)
    else {
      const idx = pixels[p]
      rgba.set([palette[idx * 3], palette[idx * 3 + 1], palette[idx * 3 + 2], idx < trns.length ? trns[idx] : 255], p * 4)
    }
  }
  const at = (x: number, y: number): [number, number, number, number] => {
    const o = (y * width + x) * 4
    return [rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3]]
  }
  return { width, height, rgba, at }
}
