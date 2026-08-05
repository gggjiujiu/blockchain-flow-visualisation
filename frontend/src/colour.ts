// Colour carries where money came from: every band is tinted by its
// origins, so one story keeps one colour all the way across the picture.

import { lab } from 'd3-color'
import type { Link, Node } from './types'

const MAX_COLOURED_ORIGINS = 6

// Carried over from the prototype, where they were picked to stay apart
// once blended. Fixed here rather than read from CSS so this file stays a
// plain function of its input.
const SERIES = [
  '#2a78d6', // blue
  '#eb6834', // orange
  '#1baf7a', // aqua
  '#eda100', // yellow
  '#e87ba4', // magenta
  '#008300', // green
]
const OTHER = '#8a8a85'

export interface Palette {
  /** Origin key to colour. */
  colours: Map<string, string>
  /** Origins by size, largest first, for the legend. */
  ranked: [string, number][]
}

type KindOf = (nodeId: string) => string

export const kindLookup = (nodes: Node[]): KindOf => {
  const kinds = new Map(nodes.map((node) => [node.id, node.kind]))
  return (id) => kinds.get(id) ?? 'address'
}

export const addressLookup = (nodes: Node[]) => {
  const addresses = new Map(nodes.map((node) => [node.id, node.address]))
  return (id: string) => addresses.get(id) ?? id
}

// All mints are the same story, new money, so they share one colour
// however many hops out they sit.
export const originKey = (originId: string, kindOf: KindOf): string =>
  kindOf(originId) === 'mint' ? 'mint' : originId

/**
 * Slots are handed out to the largest origins first and never cycled, so
 * an origin keeps its colour as the picture changes.
 *
 * Size is counted where money enters the picture, on the bands leaving an
 * origin, which is the only place origin and payer are the same node.
 * Counting every band instead would count the same satoshi again at each
 * hop it travels, and rank long chains above big ones.
 */
export function buildPalette(links: Link[], kindOf: KindOf): Palette {
  const totals = new Map<string, number>()
  for (const link of links) {
    for (const origin of link.origins) {
      if (origin.origin !== link.source) continue
      const key = originKey(origin.origin, kindOf)
      totals.set(key, (totals.get(key) ?? 0) + origin.amount)
    }
  }

  const ranked = [...totals].sort((a, b) => b[1] - a[1])
  const colours = new Map<string, string>()
  ranked.forEach(([key], index) => {
    colours.set(key, index < MAX_COLOURED_ORIGINS ? SERIES[index] : OTHER)
  })
  return { colours, ranked }
}

/**
 * One colour per band: the origins blended in the proportions they arrive
 * in, mixed in Lab so the result reads as a real mixture rather than a
 * muddy average of RGB numbers.
 */
export function blend(link: Link, palette: Palette, kindOf: KindOf): string {
  let l = 0
  let a = 0
  let b = 0
  let weight = 0
  for (const origin of link.origins) {
    const colour = lab(palette.colours.get(originKey(origin.origin, kindOf)) ?? OTHER)
    l += colour.l * origin.amount
    a += colour.a * origin.amount
    b += colour.b * origin.amount
    weight += origin.amount
  }
  if (weight === 0) return OTHER
  return lab(l / weight, a / weight, b / weight).formatHex()
}
