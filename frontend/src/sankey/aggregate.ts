// Keeping the picture readable: a node shows at most a handful of bands on
// each side, and the rest are rolled into one. Real queries produce
// hundreds of tiny bands into a single node, and a Sankey draws them as
// hairlines that are unreadable yet still take up a row each.
//
// All of this works on links. Which nodes to draw is read back off the
// links that survive, because whether a node belongs in the picture
// depends on all of its links across every event, and deciding that
// directly is easy to get wrong.

import type { Link, Node } from '../types'

export const OTHERS_PREFIX = 'others:'

/** A rolled-up band knows what it stands for, so it can be opened. */
export interface OthersLink extends Link {
  /** The links this one replaces. */
  members: Link[]
  /** Identifies the group, and is what `expanded` holds. */
  groupKey: string
}

export const isOthers = (link: Link): link is OthersLink =>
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

/** The end that gets hidden when a link is rolled up. */
const outerEnd = (link: Link): string =>
  link.hop > 0 ? link.source : link.target

/** The other end, the one nearer the seed. An edge always runs from the
 * outer end towards the seed, whichever side of it we are on. */
const innerEnd = (link: Link): string =>
  link.hop > 0 ? link.target : link.source

/**
 * Everything reachable outwards from these nodes, within one event. When a
 * band is rolled up its far end goes with it, and so must whatever hangs
 * off that end, or the picture is left with links pointing at nodes that
 * were never drawn.
 */
function hiddenBehind(roots: Set<string>, links: Link[], event_id: string): Set<string> {
  const hidden = new Set(roots)
  let growing = true
  while (growing) {
    growing = false
    for (const link of links) {
      if (link.event_id !== event_id) continue
      // The node one step further out is hidden when the inner one is.
      const outer = outerEnd(link)
      if (hidden.has(innerEnd(link)) && !hidden.has(outer)) {
        hidden.add(outer)
        growing = true
      }
    }
  }
  return hidden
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
    const ranked = [...group].sort((a, b) => b.value - a.value)
    kept.push(...ranked.slice(0, limit))
    rolledUp.push({ key, members: ranked.slice(limit) })
  }

  // Whatever hangs off a rolled-up band goes with it. Hiding is per event,
  // like the grouping: one address funds several of the seed's outflows,
  // so rolling it up in one event must not remove the band it has in
  // another.
  const hiddenIn = (event_id: string, node: string) => `${event_id} ${node}`
  const hidden = new Set<string>()
  for (const { members } of rolledUp) {
    const event_id = members[0].event_id
    for (const node of hiddenBehind(new Set(members.map(outerEnd)), links, event_id)) {
      hidden.add(hiddenIn(event_id, node))
    }
  }

  const surviving = kept.filter(
    (link) =>
      !hidden.has(hiddenIn(link.event_id, link.source)) &&
      !hidden.has(hiddenIn(link.event_id, link.target)),
  )

  // A group whose own inner end went with someone else's roll-up is not in
  // the picture at all, so it gets no band either. Without this the tidying
  // above would drop its ordinary bands while its rolled-up one survived,
  // leaving a lone band pointing at a node nothing else reaches. Nothing
  // cancels itself here: rolling a group up hides ends on its outer side,
  // never the one it hangs from.
  const bundles: Link[] = rolledUp
    .filter(({ members }) => !hidden.has(hiddenIn(members[0].event_id, innerEnd(members[0]))))
    .map(({ key, members }) => {
      const first = members[0]
      const value = members.reduce((sum, link) => sum + link.value, 0)
      const stand = `${OTHERS_PREFIX}${key}`
      return {
        ...first,
        source: first.hop > 0 ? stand : first.source,
        target: first.hop > 0 ? first.target : stand,
        value,
        // A bundle mixes whatever its members were stopped for, so it
        // claims no single reason of its own.
        stop: null,
        details: members.flatMap((link) => link.details),
        origins: members.flatMap((link) => link.origins),
        members,
        groupKey: key,
      } as OthersLink
    })

  // A stand-in node per bundle, named by how many it speaks for.
  const stands: Node[] = bundles.map((bundle) => {
    const stand = bundle.hop > 0 ? bundle.source : bundle.target
    return {
      id: stand as string,
      address: `${(bundle as OthersLink).members.length} more`,
      hop: bundle.hop > 0 ? bundle.hop : bundle.hop - 1,
      kind: 'others',
    }
  })

  const drawn = [...surviving, ...bundles]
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
        },
      )
    }
  }
  return [...wanted.values()]
}
