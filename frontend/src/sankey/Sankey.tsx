import { useEffect, useMemo, useRef, useState } from 'react'
import {
  sankey,
  sankeyLinkHorizontal,
  type SankeyLink,
  type SankeyNode,
} from 'd3-sankey'
import { isOthers } from './aggregate'
import { addressLookup, blend, buildPalette, kindLookup, originKey } from './colour'
import { btc, shortAddress, shortId, utc } from '../format'
import type { Link, Node } from '../types'

// d3-sankey only computes: it annotates the data with coordinates and
// widths and never touches the DOM. Drawing from those numbers is React's
// job below, so the two never argue over the same elements.

const NODE_WIDTH = 14
const NODE_PADDING = 16
// The top margin also leaves room for the seed's label, which sits above
// its node rather than beside it.
const MARGIN = { top: 24, right: 250, bottom: 10, left: 250 }
const MAX_WIDTH = 1400

type LayoutNode = SankeyNode<Node, Link>
type LayoutLink = SankeyLink<Node, Link>

interface Props {
  /** Already rolled up, and both non-empty. Deciding what to show belongs
   * to the caller, which also has the words for a query with nothing to
   * draw, so the layout below can count on there being a fullest column
   * to measure. */
  nodes: Node[]
  links: Link[]
  /** Called when a rolled-up band is clicked, to open what it stands for. */
  onOpenBundle: (groupKey: string) => void
}

export default function Sankey({ nodes, links, onOpenBundle }: Props) {
  const [hovered, setHovered] = useState<LayoutNode | LayoutLink | null>(null)
  // Bands of one event are never merged, so a chain reads as several
  // separate bands. Lighting the whole event at once is what puts them
  // back together: hover to follow one, click to keep it lit.
  const [pinned, setPinned] = useState<string | null>(null)
  const tipRef = useRef<HTMLDivElement>(null)
  const hideTimer = useRef<number | null>(null)
  const following = useRef(true)

  const layout = useMemo(() => {
    const kindOf = kindLookup(nodes)
    const addressOf = addressLookup(nodes)
    const palette = buildPalette(links, kindOf)

    const maxHop = Math.max(...nodes.map((node) => node.hop))

    // Nodes are spread across one column per hop, so the picture only has
    // to be as tall as its fullest column. Counting every node instead
    // would stack the columns as if they followed one another, and grow
    // the height several times over once there are a few hops.
    const perHop = new Map<number, number>()
    for (const node of nodes) {
      perHop.set(node.hop, (perHop.get(node.hop) ?? 0) + 1)
    }
    const fullest = Math.max(...perHop.values())

    const height = fullest * (NODE_PADDING + 20) + MARGIN.top + MARGIN.bottom
    const width = Math.min(window.innerWidth - 48, MAX_WIDTH)

    // Hop decides the column: the seed (hop 0) in the middle, each hop
    // upstream one column to its left and each hop downstream one to its
    // right. Letting the layout work it out instead would put a payer we
    // simply stopped following in the leftmost column, as if it were a
    // source.
    const generator = sankey<Node, Link>()
      .nodeId((node) => node.id)
      .nodeAlign((node) => maxHop - node.hop)
      .nodeWidth(NODE_WIDTH)
      .nodePadding(NODE_PADDING)
      .extent([
        [MARGIN.left, MARGIN.top],
        [width - MARGIN.right, height - MARGIN.bottom],
      ])

    // The layout mutates what it is given, so hand it a copy.
    const graph = generator({
      nodes: nodes.map((node) => ({ ...node })),
      links: links.map((link) => ({ ...link })),
    })

    return { ...graph, palette, kindOf, addressOf, width, height }
  }, [nodes, links])

  const { palette, kindOf, addressOf } = layout
  const path = sankeyLinkHorizontal<Node, Link>()
  // Hover to follow a chain, click to keep it lit.
  const lit =
    hovered !== null && 'event_id' in hovered ? hovered.event_id : pinned

  // A long tooltip is worth reading, and reading it means reaching it with
  // the pointer. Leaving a band therefore does not put the tooltip away at
  // once: the pause is long enough to cross the gap, and arriving on the
  // tooltip cancels it. Landing on another band cancels it too, so moving
  // along a chain still feels immediate.
  const cancelHide = () => {
    if (hideTimer.current !== null) {
      clearTimeout(hideTimer.current)
      hideTimer.current = null
    }
  }
  const show = (what: LayoutNode | LayoutLink) => {
    cancelHide()
    following.current = true
    setHovered(what)
  }
  const hideSoon = () => {
    cancelHide()
    // Stops where it is. While it still follows the pointer it sits a fixed
    // distance ahead, so moving towards it only pushes it along and it can
    // never be caught.
    following.current = false
    hideTimer.current = window.setTimeout(() => setHovered(null), 200)
  }
  useEffect(() => cancelHide, [])

  // Written straight to the node so following the pointer never re-renders
  // the picture; only which band is hovered is React's business.
  const moveTip = (event: React.MouseEvent) => {
    const tip = tipRef.current
    if (tip === null || !following.current) return
    // Flipped to the other side of the pointer rather than squeezed against
    // the edge, so a tooltip near the bottom of the window stays whole and
    // stays out from under the pointer.
    const gap = 14
    const { offsetWidth: width, offsetHeight: height } = tip
    const right = event.clientX + gap + width < window.innerWidth
    const below = event.clientY + gap + height < window.innerHeight
    tip.style.left = `${Math.max(8, right ? event.clientX + gap : event.clientX - gap - width)}px`
    tip.style.top = `${Math.max(8, below ? event.clientY + gap : event.clientY - gap - height)}px`
  }

  return (
    <div className="chart">
      <ul className="legend">
        {palette.ranked.map(([key, total]) => (
          <li key={key}>
            <span className="swatch" style={{ background: palette.colours.get(key) }} />
            {key === 'mint' ? '⛏ mint' : shortId(addressOf(key))} · {btc(total)}
          </li>
        ))}
      </ul>

      <svg width={layout.width} height={layout.height} onMouseMove={moveTip}>
        <g>
          {layout.links.map((link, index) => (
            <path
              key={index}
              className={`link${lit !== null && link.event_id !== lit ? ' faded' : ''}`}
              d={path(link) ?? undefined}
              stroke={blend(link, palette, kindOf)}
              // A band's width is its share of the money, which leaves the
              // small ones a hairline when amounts span orders of
              // magnitude. Once a chain is lit the question is where it
              // goes, not how much, so give it enough width to follow.
              strokeWidth={
                lit === link.event_id
                  ? Math.max(3, link.width ?? 1)
                  : Math.max(1, link.width ?? 1)
              }
              onMouseEnter={() => show(link)}
              onMouseLeave={hideSoon}
              // A bundle opens on click; an ordinary band pins its chain.
              onClick={() =>
                isOthers(link)
                  ? onOpenBundle(link.groupKey)
                  : setPinned(pinned === link.event_id ? null : link.event_id)
              }
            />
          ))}
        </g>

        <g>
          {layout.nodes.map((node) => (
            <g key={node.id} className="node">
              <rect
                x={node.x0}
                y={node.y0}
                width={(node.x1 ?? 0) - (node.x0 ?? 0)}
                height={Math.max(1, (node.y1 ?? 0) - (node.y0 ?? 0))}
                className={node.kind}
                fill={node.kind === 'mint' ? palette.colours.get('mint') : undefined}
                onMouseEnter={() => show(node)}
                onMouseLeave={hideSoon}
              />
              {/* Labels point away from the picture so nothing overlaps the
                  bands. The seed has bands on both sides, so its label goes
                  above it. */}
              <text
                x={
                  node.hop > 0
                    ? (node.x0 ?? 0) - 6
                    : node.hop < 0
                      ? (node.x1 ?? 0) + 6
                      : ((node.x0 ?? 0) + (node.x1 ?? 0)) / 2
                }
                y={node.hop === 0 ? (node.y0 ?? 0) - 6 : ((node.y0 ?? 0) + (node.y1 ?? 0)) / 2}
                dy={node.hop === 0 ? undefined : '0.35em'}
                textAnchor={node.hop > 0 ? 'end' : node.hop < 0 ? 'start' : 'middle'}
              >
                {shortAddress(node.address)}
              </text>
            </g>
          ))}
        </g>
      </svg>

      <div
        ref={tipRef}
        className={`tip${hovered === null ? '' : ' visible'}`}
        onMouseEnter={cancelHide}
        onMouseLeave={() => setHovered(null)}
      >
        {hovered !== null &&
          ('event_id' in hovered ? (
            <LinkTip link={hovered} kindOf={kindOf} addressOf={addressOf} />
          ) : (
            <NodeTip node={hovered} />
          ))}
      </div>
    </div>
  )
}

function NodeTip({ node }: { node: LayoutNode }) {
  return (
    <>
      <b>{node.address}</b>
      <div className="dim">
        hop {node.hop} · {btc(node.value ?? 0)}
      </div>
    </>
  )
}

function LinkTip({
  link,
  kindOf,
  addressOf,
}: {
  link: LayoutLink
  kindOf: (id: string) => string
  addressOf: (id: string) => string
}) {
  // One line per deposit. The same deposit can appear twice in a band,
  // once for each downstream payment it was traced for, so add those up.
  const byTx = new Map<string, { block_timestamp: number; amount: number }>()
  for (const detail of link.details) {
    const seen = byTx.get(detail.via_tx)
    byTx.set(detail.via_tx, {
      block_timestamp: detail.block_timestamp,
      amount: (seen?.amount ?? 0) + detail.amount,
    })
  }

  // One line per origin, for the same reason. A rolled-up band strings its
  // members' lists together, and one origin can feed several of them, so
  // without this the same address appears once per member, each time with
  // a fraction of what it really contributed. Mints share a key here as
  // they do in the colouring, being one story wherever they sit.
  const byOrigin = new Map<string, number>()
  for (const origin of link.origins) {
    const key = originKey(origin.origin, kindOf)
    byOrigin.set(key, (byOrigin.get(key) ?? 0) + origin.amount)
  }

  // Largest first, so the lines worth reading are the ones at the top.
  const origins = [...byOrigin].sort((a, b) => b[1] - a[1])
  const deposits = [...byTx].sort((a, b) => b[1].amount - a[1].amount)

  return (
    <>
      <b>{btc(link.value ?? 0)}</b>
      {link.stop !== null && <span className="dim"> · {link.stop}</span>}
      <div className="dim">event {shortId(link.event_id)}</div>

      <div className="tip-heading">from</div>
      {origins.map(([key, amount]) => (
        <div key={key}>
          {key === 'mint' ? '⛏ mint' : shortId(addressOf(key))}{' '}
          <span className="dim">
            {((amount / (link.value ?? 1)) * 100).toFixed(1)}% · {btc(amount)}
          </span>
        </div>
      ))}

      <div className="tip-heading">deposits</div>
      {deposits.map(([via_tx, detail]) => (
        <div key={via_tx} className="dim">
          {utc(detail.block_timestamp)} · {btc(detail.amount)} · {shortId(via_tx)}
        </div>
      ))}
    </>
  )
}
