// Where the money in the picture started, and how big each of those
// starting points is. The colouring and the origins panel both ask this,
// and they have to agree, so the rule for counting lives here once.

import type { Link, Unit } from '../types'

/**
 * How much each origin put into these bands, largest first.
 *
 * An origin is a node, which is to say one address at one hop, and two
 * hops of the same address stay apart: the picture draws them as two
 * blocks with two bands, and a list that merged them would not match what
 * is on screen. Mints are no exception, though everything the money was
 * created in shares one colour, which is where that story is told.
 *
 * Counted where money enters the picture, on the bands leaving an origin,
 * which is the only place origin and payer are the same node. Counting
 * every band instead would count the same satoshi again at each hop it
 * travels, and rank long chains above big ones.
 */
export function originTotals(links: Link[]): [string, bigint][] {
  const totals = new Map<string, bigint>()
  for (const link of links) {
    for (const origin of link.origins) {
      if (origin.origin !== link.source) continue
      totals.set(origin.origin, (totals.get(origin.origin) ?? 0n) + origin.amount)
    }
  }
  return [...totals].sort((a, b) => descending(a[1], b[1]))
}

/** Largest first. Subtracting would give a BigInt, and a comparator has to
 * answer with a number. */
export const descending = (a: bigint, b: bigint): number =>
  a < b ? 1 : a > b ? -1 : 0

/** One address, with every hop it is an origin at added together. */
export interface AddressTotal {
  address: string
  /** The hops it is an origin at, in order, almost always just one. */
  hops: number[]
  total: bigint
}

/**
 * The same origins counted by address instead of by node, largest first.
 *
 * A node is one address at one hop, which is what the picture draws and
 * what a colour belongs to, so that is what the rest of this file counts.
 * This answers the other question: how much money entered the picture at
 * this address, wherever the tracing happened to reach it. The two lists
 * read the same whenever no address is an origin at more than one hop,
 * which is the usual case.
 */
export function byAddress(
  totals: [string, bigint][],
  addressOf: (id: string) => string,
  hopOf: (id: string) => number | undefined,
): AddressTotal[] {
  const merged = new Map<string, AddressTotal>()
  for (const [id, amount] of totals) {
    const address = addressOf(id)
    const seen = merged.get(address)
    const hops = seen?.hops ?? []
    const hop = hopOf(id)
    if (hop !== undefined) hops.push(hop)
    merged.set(address, { address, hops, total: (seen?.total ?? 0n) + amount })
  }
  // The hops are listed so a merged row can be looked up in the list that
  // keeps them apart, so they are ordered the way that list is: outermost
  // first.
  for (const entry of merged.values()) entry.hops.sort((a, b) => b - a)
  return [...merged.values()].sort(
    (a, b) => descending(a.total, b.total) || a.address.localeCompare(b.address),
  )
}

/** One order of magnitude of origin size: every origin whose amount has
 * the same power of ten, counted and added up. */
export interface SizeBand {
  /** The power of ten the band starts at, counted in whole units of the
   * query's own unit. 0 is 1 to 10 BTC on Bitcoin. */
  exponent: number
  count: number
  total: bigint
}

/** Millionths of a smallest unit in one whole one. */
const perWhole = (unit: Unit): number => 1e6 * 10 ** (unit.decimals ?? 0)

/**
 * Origins grouped by order of magnitude, largest band first, with empty
 * bands left out.
 *
 * Equal-width groups would be useless here: a real query spans eight
 * orders of magnitude, from thousands of BTC down to dust, so ten equal
 * slices would put everything but the largest few in the first one.
 */
export function bySize(totals: [string, bigint][], unit: Unit): SizeBand[] {
  const bands = new Map<number, SizeBand>()
  const per = perWhole(unit)
  for (const [, amount] of totals) {
    if (amount <= 0n) continue
    // Which band an amount lands in is a question about its magnitude, so
    // the digits a number drops do not matter here. The band's total is
    // added up exactly all the same, since that is a figure on screen.
    const exponent = Math.floor(Math.log10(Number(amount) / per))
    const band = bands.get(exponent) ?? { exponent, count: 0, total: 0n }
    bands.set(exponent, {
      exponent,
      count: band.count + 1,
      total: band.total + amount,
    })
  }
  return [...bands.values()].sort((a, b) => b.exponent - a.exponent)
}
