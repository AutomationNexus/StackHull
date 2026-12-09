import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// The docs screenshots are public files: a PNG may carry text chunks (tEXt, iTXt, zTXt), a timestamp (tIME),
// a colour profile or EXIF. This keeps only the chunks these opaque RGB shots need, byte for byte,
// and drops every ancillary chunk (tRNS, sRGB, iCCP and the rest), so nothing about the machine that took the shot
// is shipped. tests/unit/test_docs_screenshots.py asserts the same list.

const SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
export const KEEP = ['IHDR', 'PLTE', 'IDAT', 'IEND']

export const SHOTS_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', 'docs', 'assets', 'screenshots')

/** The same PNG with only IHDR, PLTE, IDAT and IEND chunks, each copied unchanged (length, type, data, CRC). */
export function stripPng(png: Buffer): Buffer {
  if (!png.subarray(0, 8).equals(SIGNATURE)) throw new Error('not a PNG')
  const out: Buffer[] = [SIGNATURE]
  let pos = 8
  let ended = false
  while (pos < png.length) {
    const length = png.readUInt32BE(pos)
    const type = png.toString('latin1', pos + 4, pos + 8)
    const end = pos + 12 + length // length, type, data, CRC
    if (end > png.length) throw new Error(`truncated ${type} chunk`)
    if (KEEP.includes(type)) out.push(png.subarray(pos, end))
    if (type === 'IEND') { ended = true; break }
    pos = end
  }
  if (!ended) throw new Error('no IEND chunk')
  return Buffer.concat(out)
}

/** Strip and write `<name>.png` under docs/assets/screenshots; returns the path. */
export function writeShot(name: string, png: Buffer): string {
  mkdirSync(SHOTS_DIR, { recursive: true })
  const file = join(SHOTS_DIR, `${name}.png`)
  writeFileSync(file, stripPng(png))
  return file
}
