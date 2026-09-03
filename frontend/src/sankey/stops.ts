// Why tracing stopped, counted over the whole query rather than over what
// is currently drawn: rolling a band up does not change why the tracing
// behind it ended.
//
// Each side is counted against the seed's own money, which is the only
// figure both sides can be read against. Upstream that is a complete
// account: every unit is followed back until some rule stops it, and
// conservation makes the reasons add up to the seed's deposits exactly.
// Downstream it is not, because money a recipient had not spent by the
// window's end produced no edge and so carries no reason. What is left
// over is that money, kept apart from the reasons and named by whoever
// draws it.

import type { Link } from '../types'
import { descending } from './origins'

export interface StopRow {
  reason: string
  /** How many edges were not followed for this reason. */
  edges: number
  amount: bigint
}

export interface StopSide {
  /** The seed's own money on this side: what it took in, or what it paid
   * out. Every row is a share of this. */
  total: bigint
  /** How many edges stopped here, all reasons together. */
  edges: number
  rows: StopRow[]
  /** Money that stopped for no reason at all, which is money that never
   * moved again. Zero upstream, where nothing is left over. */
  remainder: bigint
}

export interface Stops {
  /** Null for a side the query did not ask for, which has no edges and no
   * total to read a share against. */
  upstream: StopSide | null
  downstream: StopSide | null
}

/** Add up the stop reasons of both sides. Upstream is everything the seed
 * was paid, downstream everything it paid out; an edge leaving the seed
 * sits at hop 0, so that is where the two part. */
export function stopTotals(links: Link[]): Stops {
  return {
    upstream: side(links.filter((link) => link.hop > 0), 1),
    downstream: side(links.filter((link) => link.hop <= 0), 0),
  }
}

/** One side's account. seedHop is the hop of the bands touching the seed,
 * whose total is what the reasons are shares of. */
function side(links: Link[], seedHop: number): StopSide | null {
  if (links.length === 0) return null

  let total = 0n
  let edges = 0
  let stopped = 0n
  const reasons = new Map<string, StopRow>()
  for (const link of links) {
    if (link.hop === seedHop) total += link.value
    for (const stop of link.stops) {
      const row = reasons.get(stop.reason) ?? { reason: stop.reason, edges: 0, amount: 0n }
      row.edges += stop.count
      row.amount += stop.amount
      reasons.set(stop.reason, row)
      edges += stop.count
      stopped += stop.amount
    }
  }

  return {
    total,
    edges,
    rows: [...reasons.values()].sort(
      (a, b) => descending(a.amount, b.amount) || a.reason.localeCompare(b.reason),
    ),
    // Never negative in a sound answer, since what stopped is a part of
    // what the seed moved; clamped so a bug elsewhere reads as nothing
    // left over rather than as a negative share.
    remainder: total > stopped ? total - stopped : 0n,
  }
}
