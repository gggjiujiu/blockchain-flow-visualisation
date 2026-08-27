// Colour carries where money came from: every band is tinted by its
// origins, so one story keeps one colour all the way across the picture.

import { lab } from 'd3-color'
import { approx } from '../format'
import { originTotals } from './origins'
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
// Newly created money keeps one colour of its own, whichever hop it turns
// up at, so a picture says at a glance how much of it was mined. It is a
// reserved slot rather than a series one: it never takes a place from the
// addresses, and it is deliberately the darkest thing here, since none of
// the twelve go near that.
export const MINT_COLOUR = '#3b2f14'

/** Mints are ordinary nodes everywhere else, but they alone are not
 * anybody, so this is the one place their address is worth asking about. */
export const MINT_ADDRESS = 'mint'

export interface Palette {
  /** Origin key to colour. */
  colours: Map<string, string>
  /** Every origin of the query, largest first. */
  ranked: [string, bigint][]
  /** What the whole query's origins add up to. */
  total: bigint
}

/** What a node id resolves to. Built from the whole query, never from what
 * is drawn: an origin can sit behind a rolled-up band and still need
 * naming in the list of where a band's money came from. */
export interface Naming {
  address: (id: string) => string
  hop: (id: string) => number | undefined
  isMint: (id: string) => boolean
  /** The whole node, for the places that name it by more than its
   * address. Undefined for an id no answer mentions. */
  node: (id: string) => Node | undefined
  /** The same, for the lists that count by address rather than by node.
   * Any of that address's nodes will do: what an address is called does
   * not change with the hop it was reached at. */
  nodeOfAddress: (address: string) => Node | undefined
}

export const naming = (nodes: Node[]): Naming => {
  const known = new Map(nodes.map((node) => [node.id, node]))
  const byAddress = new Map(nodes.map((node) => [node.address, node]))
  return {
    address: (id) => known.get(id)?.address ?? id,
    hop: (id) => known.get(id)?.hop,
    isMint: (id) => known.get(id)?.address === MINT_ADDRESS,
    node: (id) => known.get(id),
    nodeOfAddress: (address) => byAddress.get(address),
  }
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
 *
 * Mints take the reserved colour and no slot, so the twelve are spent on
 * addresses, which are the ones worth telling apart.
 */
export function buildPalette(links: Link[], naming: Naming): Palette {
  const ranked = originTotals(links)
  const colours = new Map<string, string>()
  let slot = 0
  for (const [id] of ranked) {
    if (naming.isMint(id)) {
      colours.set(id, MINT_COLOUR)
      continue
    }
    colours.set(id, slot < MAX_COLOURED_ORIGINS ? SERIES[slot] : OTHER)
    slot += 1
  }
  return {
    colours,
    ranked,
    total: ranked.reduce((sum, [, amount]) => sum + amount, 0n),
  }
}

/**
 * One colour per band: the origins blended in the proportions they arrive
 * in, mixed in Lab so the result reads as a real mixture rather than a
 * muddy average of RGB numbers.
 */
export function blend(link: Pick<Link, 'origins'>, palette: Palette): string {
  let l = 0
  let a = 0
  let b = 0
  let weight = 0
  for (const origin of link.origins) {
    const colour = lab(palette.colours.get(origin.origin) ?? OTHER)
    // A blend is a question of proportion, and no eye can tell two mixes
    // apart by their last digits, so the amounts come in as numbers here.
    const share = approx(origin.amount)
    l += colour.l * share
    a += colour.a * share
    b += colour.b * share
    weight += share
  }
  if (weight === 0) return OTHER
  return lab(l / weight, a / weight, b / weight).formatHex()
}
