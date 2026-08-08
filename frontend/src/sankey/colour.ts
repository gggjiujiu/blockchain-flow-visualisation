// Colour carries where money came from: every band is tinted by its
// origins, so one story keeps one colour all the way across the picture.

import { lab } from 'd3-color'
import { originKey, originTotals } from './origins'
import type { Link, Node } from '../types'

// The first six are the prototype's, picked to stay apart once blended.
// The rest extend them, because a picture where most bands fall past the
// end of the palette is a wall of grey with no story in it.
const SERIES = [
  '#2a78d6', // blue
  '#eb6834', // orange
  '#1baf7a', // aqua
  '#eda100', // yellow
  '#e87ba4', // magenta
  '#008300', // green
  '#7b4fd6', // violet
  '#c2403d', // red
  '#0e8c9e', // teal
  '#8a6d1f', // olive
  '#d16fd6', // orchid
  '#4a7a3f', // moss
]
export const MAX_COLOURED_ORIGINS = SERIES.length
export const OTHER = '#8a8a85'

export interface Palette {
  /** Origin key to colour. */
  colours: Map<string, string>
  /** Every origin of the query, largest first. */
  ranked: [string, number][]
  /** What the whole query's origins add up to. */
  total: number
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

/**
 * Slots are handed out to the largest origins first and never cycled.
 *
 * Built from the whole answer, not from what is currently drawn, so that
 * an address keeps one colour for as long as the query does. Ranking only
 * the drawn bands would shuffle the order every time bands were rolled up,
 * and an address would change colour because other addresses left, which
 * is no reason at all.
 *
 * Past the end of the palette everyone shares one grey. That is why a
 * legend can say nothing about them one by one, and why they are worth a
 * page of their own.
 */
export function buildPalette(links: Link[], kindOf: KindOf): Palette {
  const ranked = originTotals(links, kindOf)
  const colours = new Map<string, string>()
  ranked.forEach(([key], index) => {
    colours.set(key, index < MAX_COLOURED_ORIGINS ? SERIES[index] : OTHER)
  })
  return {
    colours,
    ranked,
    total: ranked.reduce((sum, [, amount]) => sum + amount, 0),
  }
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
