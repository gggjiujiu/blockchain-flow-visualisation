// Keeping the picture readable: a node shows at most a handful of bands on
// each side, and the rest are rolled into one. Real queries produce
// hundreds of tiny bands into a single node, and a Sankey draws them as
// hairlines that are unreadable yet still take up a row each.
//
// All of this works on links. Which nodes to draw is read back off the
// links that survive, because whether a node belongs in the picture
// depends on all of its links across every event, and deciding that
// directly is easy to get wrong.

import { descending } from './origins'
import type { Link, LinkStop, Node } from '../types'

export const OTHERS_PREFIX = 'others:'

/** A rolled-up band knows what it stands for, so it can be opened. */
export interface OthersLink extends Link {
  /** The links this one replaces. */
  members: Link[]
  /** Identifies the group, and is what `expanded` holds. */
  groupKey: string
}

export const isOthers = <T extends object>(link: T): link is T & OthersLink =>
  'members' in link

/**
 * A link's group is the node nearer the seed plus the event, so bands of
 * different events are never mixed: highlighting one causal chain has to
 * keep working.
 *
 * The crowded end differs by side. Upstream, many sources point at one
 * target, so the target is the group. Downstream, one source fans out to
 * many targets, so the source is.
 */
const groupKeyOf = (link: Link): string =>
  link.hop > 0
    ? `in:${link.target}:${link.event_id}`
    : `out:${link.source}:${link.event_id}`

/** The far end of a band, the one a step further from the seed. */
const outerEnd = (link: Link): string =>
  link.hop > 0 ? link.source : link.target

/** The near end, the one a step closer to the seed. An edge always runs
 * from the outer end towards the seed, whichever side of it we are on. */
const innerEnd = (link: Link): string =>
  link.hop > 0 ? link.target : link.source

/**
 * The bands that can still be reached from the seed, walking outwards.
 *
 * A band is drawn when its near end has been reached, and reaching it puts
 * the band's far end within reach in turn. Rolling a group up leaves its
 * members off this list, so nothing beyond them is ever reached, which is
 * what folds a whole branch away with the band that stood for it.
 *
 * Asked the other way round, from each rolled-up band outwards, this goes
 * wrong wherever a node has more than one way in. A mint is one node for
 * every block ever mined, so hundreds of payers hang off it: rolling up
 * one of them condemned the mint, and with it every band it fed, payers
 * still on the picture included. Reachability asks only about the band in
 * front of it, so a shared node keeps whatever still leads to it.
 *
 * Events walk separately, each being its own causal chain.
 */
function reachable(links: Link[], seeds: Set<string>): Set<Link> {
  const drawn = new Set<Link>()
  const arrived = new Map<string, Set<string>>()
  const at = (event_id: string) => {
    const seen = arrived.get(event_id)
    if (seen !== undefined) return seen
    const fresh = new Set(seeds)
    arrived.set(event_id, fresh)
    return fresh
  }

  let growing = true
  while (growing) {
    growing = false
    for (const link of links) {
      if (drawn.has(link)) continue
      const here = at(link.event_id)
      if (!here.has(innerEnd(link))) continue
      drawn.add(link)
      here.add(outerEnd(link))
      growing = true
    }
  }
  return drawn
}

/**
 * Why the bands inside a bundle were not followed, added up by reason and
 * ordered the way the backend orders them, largest first.
 *
 * A bundle rolls up the smallest bands of a group whether they were
 * followed or not, so this can cover only part of what it carries. That is
 * what the amounts are for: they say how much of the bundle stopped, and
 * the rest of it went on.
 */
function mergeStops(members: Link[]): LinkStop[] {
  const merged = new Map<string, LinkStop>()
  for (const stop of members.flatMap((link) => link.stops)) {
    const seen = merged.get(stop.reason)
    merged.set(stop.reason, {
      reason: stop.reason,
      amount: (seen?.amount ?? 0n) + stop.amount,
      count: (seen?.count ?? 0) + stop.count,
    })
  }
  return [...merged.values()].sort(
    (a, b) => descending(a.amount, b.amount) || a.reason.localeCompare(b.reason),
  )
}

/** A group the reader has opened, described well enough to offer closing
 * it again. Once open there is no bundle left on the picture to click, so
 * the way back has to be offered somewhere else. */
export interface OpenedGroup {
  groupKey: string
  /** The node the bands fan into or out of, and its address. */
  address: string
  eventId: string
  /** True when the bands run into the node, false when they leave it. */
  inward: boolean
  /** How many bands would go back into a bundle if this were closed, which
   * is the number the bundle was labelled with before it was opened. The
   * group's own size would count bands that were never rolled up. */
  hiding: number
}

export interface Aggregated {
  nodes: Node[]
  links: Link[]
  opened: OpenedGroup[]
}

/**
 * Show the `limit` largest bands of each group and roll the rest into one,
 * except for the groups named in `expanded`, which are left whole, and for
 * groups only one over the limit, where rolling up would save nothing.
 */
export function aggregate(
  nodes: Node[],
  links: Link[],
  limit: number,
  expanded: Set<string>,
): Aggregated {
  const groups = new Map<string, Link[]>()
  for (const link of links) {
    const key = groupKeyOf(link)
    const group = groups.get(key)
    if (group === undefined) groups.set(key, [link])
    else group.push(link)
  }

  const addresses = new Map(nodes.map((node) => [node.id, node.address]))
  const kept: Link[] = []
  const rolledUp: { key: string; members: Link[] }[] = []
  const opened: OpenedGroup[] = []

  for (const [key, group] of groups) {
    // One over the limit is left alone: a bundle standing for a single
    // band would take the same row and the same node as the band it
    // replaces, saving nothing while hiding which address it was and
    // asking for a click to find out.
    if (group.length <= limit + 1 || expanded.has(key)) {
      // Only groups that would otherwise be rolled up are worth reporting:
      // the rest are whole because they are small, not because anyone
      // opened them, and closing them would do nothing.
      if (expanded.has(key) && group.length > limit + 1) {
        const inner = innerEnd(group[0])
        opened.push({
          groupKey: key,
          address: addresses.get(inner) ?? inner,
          eventId: group[0].event_id,
          inward: group[0].hop > 0,
          hiding: group.length - limit,
        })
      }
      kept.push(...group)
      continue
    }
    const ranked = [...group].sort((a, b) => descending(a.value, b.value))
    kept.push(...ranked.slice(0, limit))
    rolledUp.push({ key, members: ranked.slice(limit) })
  }

  const bundles: Link[] = rolledUp
    .map(({ key, members }) => {
      const first = members[0]
      const value = members.reduce((sum, link) => sum + link.value, 0n)
      const stand = `${OTHERS_PREFIX}${key}`
      return {
        ...first,
        source: first.hop > 0 ? stand : first.source,
        target: first.hop > 0 ? first.target : stand,
        value,
        stops: mergeStops(members),
        details: members.flatMap((link) => link.details),
        origins: members.flatMap((link) => link.origins),
        members,
        groupKey: key,
      } as OthersLink
    })

  // Everything that could be drawn, before asking what still leads back to
  // the seed. A rolled-up group's members are not among them: the bundle
  // stands for their money, and being unreachable is exactly what folds
  // away whatever hung off them.
  const candidates = [...kept, ...bundles]
  const seeds = new Set(nodes.filter((node) => node.hop === 0).map((node) => node.id))
  const reached = reachable(candidates, seeds)
  const drawn = candidates.filter((link) => reached.has(link))

  // A stand-in node per bundle that survived, named by how many it speaks
  // for.
  const stands: Node[] = drawn.filter(isOthers).map((bundle) => {
    const stand = bundle.hop > 0 ? bundle.source : bundle.target
    return {
      id: stand as string,
      address: `${bundle.members.length} more`,
      hop: bundle.hop > 0 ? bundle.hop : bundle.hop - 1,
      kind: 'others',
      label: null,
    }
  })

  return { nodes: nodesOf(drawn, [...nodes, ...stands]), links: drawn, opened }
}

/** The nodes the surviving links mention, in the order they first appear. */
function nodesOf(links: Link[], all: Node[]): Node[] {
  const known = new Map(all.map((node) => [node.id, node]))
  const wanted = new Map<string, Node>()

  for (const link of links) {
    for (const [id, hop] of [
      [link.source, link.hop],
      [link.target, link.hop - 1],
    ] as [string, number][]) {
      if (wanted.has(id)) continue
      wanted.set(
        id,
        known.get(id) ?? {
          id,
          address: id,
          hop,
          kind: 'others',
          label: null,
        },
      )
    }
  }
  return [...wanted.values()]
}
