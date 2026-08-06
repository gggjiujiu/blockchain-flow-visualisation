import { useMemo, useRef, useState } from 'react'
import {
  sankey,
  sankeyLinkHorizontal,
  type SankeyLink,
  type SankeyNode,
} from 'd3-sankey'
import { aggregate, isOthers, type OthersLink } from './aggregate'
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
  nodes: Node[]
  links: Link[]
}

export default function Sankey({ nodes, links }: Props) {
  const [hovered, setHovered] = useState<LayoutNode | LayoutLink | null>(null)
  // Bands of one event are never merged, so a chain reads as several
  // separate bands. Lighting the whole event at once is what puts them
  // back together: hover to follow one, click to keep it lit.
  const [pinned, setPinned] = useState<string | null>(null)
  // How many bands a node shows on each side before the rest are rolled
  // up, and which of those bundles the reader has opened.
  const [limit, setLimit] = useState(10)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const tipRef = useRef<HTMLDivElement>(null)

  const layout = useMemo(() => {
    // Rolled up before the layout runs, so the picture is measured and
    // spaced for what is actually drawn.
    const shown = aggregate(nodes, links, limit, expanded)
    const { nodes: keptNodes, links: keptLinks } = shown

    const kindOf = kindLookup(keptNodes)
    const addressOf = addressLookup(keptNodes)
    const palette = buildPalette(keptLinks, kindOf)

    const maxHop = Math.max(...keptNodes.map((node) => node.hop))

    // Nodes are spread across one column per hop, so the picture only has
    // to be as tall as its fullest column. Counting every node instead
    // would stack the columns as if they followed one another, and grow
    // the height several times over once there are a few hops.
    const perHop = new Map<number, number>()
    for (const node of keptNodes) {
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
      nodes: keptNodes.map((node) => ({ ...node })),
      links: keptLinks.map((link) => ({ ...link })),
    })

    return { ...graph, palette, kindOf, addressOf, width, height }
  }, [nodes, links, limit, expanded])

  const { palette, kindOf, addressOf } = layout
  const path = sankeyLinkHorizontal<Node, Link>()
  // Hover to follow a chain, click to keep it lit.
  const lit =
    hovered !== null && 'event_id' in hovered ? hovered.event_id : pinned

  const toggleExpanded = (groupKey: string) => {
    const next = new Set(expanded)
    if (!next.delete(groupKey)) next.add(groupKey)
    setExpanded(next)
  }

  // Written straight to the node so following the pointer never re-renders
  // the picture; only which band is hovered is React's business.
  const moveTip = (event: React.MouseEvent) => {
    const tip = tipRef.current
    if (tip === null) return
    tip.style.left = `${Math.min(event.clientX + 14, window.innerWidth - 360)}px`
    tip.style.top = `${event.clientY + 14}px`
  }

  return (
    <div className="chart">
      <div className="controls">
        <label>
          Bands per node
          <input
            type="number"
            min="1"
            value={limit}
            onChange={(e) => setLimit(Math.max(1, Number(e.target.value)))}
          />
        </label>
        {expanded.size > 0 && (
          <button type="button" onClick={() => setExpanded(new Set())}>
            Collapse all ({expanded.size})
          </button>
        )}
      </div>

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
              onMouseEnter={() => setHovered(link)}
              onMouseLeave={() => setHovered(null)}
              // A bundle opens on click; an ordinary band pins its chain.
              onClick={() =>
                isOthers(link)
                  ? toggleExpanded(link.groupKey)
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
                onMouseEnter={() => setHovered(node)}
                onMouseLeave={() => setHovered(null)}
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

      <div ref={tipRef} className={`tip${hovered === null ? '' : ' visible'}`}>
        {hovered !== null &&
          ('event_id' in hovered ? (
            <LinkTip link={hovered} palette={palette} kindOf={kindOf} addressOf={addressOf} />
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
  palette,
  kindOf,
  addressOf,
}: {
  link: LayoutLink
  palette: ReturnType<typeof buildPalette>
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

  return (
    <>
      <b>{btc(link.value ?? 0)}</b>
      {link.stop !== null && <span className="dim"> · {link.stop}</span>}
      <div className="dim">event {shortId(link.event_id)}</div>

      <div className="tip-heading">from</div>
      {link.origins.map((origin) => {
        const key = originKey(origin.origin, kindOf)
        return (
          <div key={origin.origin}>
            {key === 'mint' ? '⛏ mint' : shortId(addressOf(origin.origin))}{' '}
            <span className="dim">
              {((origin.amount / (link.value ?? 1)) * 100).toFixed(1)}% · {btc(origin.amount)}
            </span>
          </div>
        )
      })}

      <div className="tip-heading">deposits</div>
      {[...byTx].map(([via_tx, detail]) => (
        <div key={via_tx} className="dim">
          {utc(detail.block_timestamp)} · {btc(detail.amount)} · {shortId(via_tx)}
        </div>
      ))}
    </>
  )
}
