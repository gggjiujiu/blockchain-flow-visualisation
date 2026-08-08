import { useEffect, useMemo, useRef, useState } from 'react'
import {
  sankey,
  sankeyLinkHorizontal,
  type SankeyLink,
  type SankeyNode,
} from 'd3-sankey'
import { isOthers, type OthersLink } from './aggregate'
import { addressLookup, blend, kindLookup, type Palette } from './colour'
import { originKey } from './origins'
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
// Enough to lay a picture out on before the first measurement arrives. The
// real width comes from the element itself a moment later.
const FALLBACK_WIDTH = 900

type LayoutNode = SankeyNode<Node, Link>
type LayoutLink = SankeyLink<Node, Link>

interface Props {
  /** Already rolled up, and both non-empty. Deciding what to show belongs
   * to the caller, which also has the words for a query with nothing to
   * draw, so the layout below can count on there being a fullest column
   * to measure. */
  nodes: Node[]
  links: Link[]
  /** Which colour belongs to which origin. Worked out by the caller, which
   * also has the legend that explains it, so the two cannot disagree. */
  palette: Palette
  /** Called when a rolled-up band is clicked, to open what it stands for. */
  onOpenBundle: (groupKey: string) => void
}

export default function Sankey({ nodes, links, palette, onOpenBundle }: Props) {
  const [hovered, setHovered] = useState<LayoutNode | LayoutLink | null>(null)
  // Bands of one event are never merged, so a chain reads as several
  // separate bands. Lighting the whole event at once is what puts them
  // back together: hover to follow one, click to keep it lit.
  const [pinned, setPinned] = useState<string | null>(null)
  // The band whose details are open, held as a copy of what was hovered so
  // the window keeps saying what it said when it was opened.
  const [detail, setDetail] = useState<LayoutLink | null>(null)
  const tipRef = useRef<HTMLDivElement>(null)
  const dialogRef = useRef<HTMLDialogElement>(null)
  const chartRef = useRef<HTMLDivElement>(null)
  // The band a right-click landed on, and where on the page it happened.
  // What can be done to a band does not fit on a tooltip that vanishes as
  // soon as it is approached, so it lives behind a menu instead.
  const [menu, setMenu] = useState<{ link: LayoutLink; x: number; y: number } | null>(null)
  // Measured from the element rather than taken from the window, so the
  // picture fills whatever room it is actually given and follows it when
  // that room changes. Reading the window instead left the drawing at the
  // size the page happened to be when it was last laid out.
  const [width, setWidth] = useState(FALLBACK_WIDTH)

  useEffect(() => {
    const chart = chartRef.current
    if (chart === null) return
    const observer = new ResizeObserver(([entry]) => {
      setWidth(Math.round(entry.contentRect.width))
    })
    observer.observe(chart)
    return () => observer.disconnect()
  }, [])

  // Any click that is not on the menu dismisses it, as does Esc. Listening
  // on the window rather than on a backdrop of our own keeps the picture
  // underneath live, so the next right-click lands on the band it is over.
  useEffect(() => {
    if (menu === null) return
    const dismiss = () => setMenu(null)
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMenu(null)
    }
    window.addEventListener('pointerdown', dismiss)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('pointerdown', dismiss)
      window.removeEventListener('keydown', onKey)
    }
  }, [menu])

  const layout = useMemo(() => {
    const kindOf = kindLookup(nodes)
    const addressOf = addressLookup(nodes)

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

    return { ...graph, kindOf, addressOf, height }
  }, [nodes, links, width])

  const { kindOf, addressOf } = layout
  const path = sankeyLinkHorizontal<Node, Link>()
  // Hover to follow a chain, click to keep it lit.
  const lit =
    hovered !== null && 'event_id' in hovered ? hovered.event_id : pinned

  // Opened as a modal so the browser handles Esc and the backdrop, which
  // saves writing focus handling of our own.
  useEffect(() => {
    const dialog = dialogRef.current
    if (dialog === null) return
    if (detail !== null && !dialog.open) dialog.showModal()
    if (detail === null && dialog.open) dialog.close()
  }, [detail])

  // The tooltip goes away as the window opens: two accounts of the same
  // band, one of them chasing the pointer, is a mess.
  const openDetail = (link: LayoutLink) => {
    setMenu(null)
    setDetail(link)
    setHovered(null)
  }

  // Written straight to the node so following the pointer never re-renders
  // the picture; only which band is hovered is React's business.
  const moveTip = (event: React.MouseEvent) => {
    const tip = tipRef.current
    if (tip === null) return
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
    <div className="chart" ref={chartRef}>
      <svg width={width} height={layout.height} onMouseMove={moveTip}>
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
              // Click keeps a chain lit. Everything else a band can do is
              // on the menu, where there is room to name it.
              onClick={() => setPinned(pinned === link.event_id ? null : link.event_id)}
              onContextMenu={(event) => {
                event.preventDefault()
                setHovered(null)
                setMenu({ link, x: event.clientX, y: event.clientY })
              }}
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
            <LinkTip link={hovered} kindOf={kindOf} addressOf={addressOf} />
          ) : (
            <NodeTip node={hovered} />
          ))}
      </div>

      {menu !== null && (
        <div
          className="menu"
          style={{ left: menu.x, top: menu.y }}
          // The window listener that closes the menu fires on the way down,
          // so a click on the menu itself has to be kept from reaching it.
          onPointerDown={(event) => event.stopPropagation()}
        >
          <button type="button" onClick={() => openDetail(menu.link)}>
            Show details
          </button>
          {isOthers(menu.link) && (
            <button
              type="button"
              onClick={() => {
                onOpenBundle((menu.link as OthersLink).groupKey)
                setMenu(null)
              }}
            >
              Expand
            </button>
          )}
        </div>
      )}

      <dialog
        ref={dialogRef}
        className="detail"
        // Esc and the close button both raise this, so one handler puts the
        // state back in step however the window was dismissed.
        onClose={() => setDetail(null)}
        // A click that lands on the dialog itself rather than on anything
        // inside it is a click on the backdrop.
        onClick={(event) => {
          if (event.target === dialogRef.current) setDetail(null)
        }}
      >
        <button type="button" className="detail-close" onClick={() => setDetail(null)}>
          ✕
        </button>
        {detail !== null && (
          <LinkDetails link={detail} kindOf={kindOf} addressOf={addressOf} />
        )}
      </dialog>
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

type Deposit = { block_timestamp: number; amount: number }
type KindOf = (id: string) => string
type AddressOf = (id: string) => string

/** How many lines of each list the tooltip shows before saying how much it
 * is leaving out. A glance is what the tooltip is for; the whole of it is
 * a click away. */
const TIP_ROWS = 3

/**
 * The two lists a band's tooltip shows, each added up and largest first.
 *
 * Both repeat before this: one deposit can be traced for several downstream
 * payments, and a rolled-up band strings its members' lists together, so
 * without adding up, the same address or transaction appears several times,
 * each with a fraction of what it really carried. Mints share a key here as
 * they do in the colouring, being one story wherever they sit.
 */
function summarise(link: LayoutLink, kindOf: KindOf) {
  const byTx = new Map<string, Deposit>()
  for (const detail of link.details) {
    const seen = byTx.get(detail.via_tx)
    byTx.set(detail.via_tx, {
      block_timestamp: detail.block_timestamp,
      amount: (seen?.amount ?? 0) + detail.amount,
    })
  }

  const byOrigin = new Map<string, number>()
  for (const origin of link.origins) {
    const key = originKey(origin.origin, kindOf)
    byOrigin.set(key, (byOrigin.get(key) ?? 0) + origin.amount)
  }

  return {
    origins: [...byOrigin].sort((a, b) => b[1] - a[1]),
    deposits: [...byTx].sort((a, b) => b[1].amount - a[1].amount),
  }
}

const originName = (key: string, addressOf: AddressOf): string =>
  key === 'mint' ? '⛏ mint' : addressOf(key)

/** The address at one end of a band. The layout replaces the ids it was
 * given with the node objects themselves. */
const endAddress = (end: LayoutLink['source']): string =>
  typeof end === 'object' ? (end as LayoutNode).address : String(end)

function LinkTip({
  link,
  kindOf,
  addressOf,
}: {
  link: LayoutLink
  kindOf: KindOf
  addressOf: AddressOf
}) {
  const { origins, deposits } = summarise(link, kindOf)
  const value = link.value ?? 1
  const share = (amount: number) => `${((amount / value) * 100).toFixed(1)}%`

  // What is left out is worth a line of its own: how many, and how much
  // they come to. Most of the time that total answers the question, and
  // when it does not the whole list is a right-click away.
  const hiddenOrigins = origins.slice(TIP_ROWS)
  const hiddenDeposits = deposits.slice(TIP_ROWS)
  const sum = (amounts: number[]) => amounts.reduce((a, b) => a + b, 0)

  return (
    <>
      <b>{btc(link.value ?? 0)}</b>
      {link.stop !== null && <span className="dim"> · {link.stop}</span>}
      <div className="dim">event {shortId(link.event_id)}</div>

      <div className="tip-heading">from ({origins.length})</div>
      {origins.slice(0, TIP_ROWS).map(([key, amount]) => (
        <div key={key}>
          {key === 'mint' ? '⛏ mint' : shortId(addressOf(key))}{' '}
          <span className="dim">
            {share(amount)} · {btc(amount)}
          </span>
        </div>
      ))}
      {hiddenOrigins.length > 0 && (
        <div className="tip-more">
          + {hiddenOrigins.length} more ·{' '}
          {share(sum(hiddenOrigins.map(([, amount]) => amount)))} ·{' '}
          {btc(sum(hiddenOrigins.map(([, amount]) => amount)))}
        </div>
      )}

      <div className="tip-heading">deposits ({deposits.length})</div>
      {deposits.slice(0, TIP_ROWS).map(([via_tx, detail]) => (
        <div key={via_tx} className="dim">
          {utc(detail.block_timestamp)} · {btc(detail.amount)} · {shortId(via_tx)}
        </div>
      ))}
      {hiddenDeposits.length > 0 && (
        <div className="tip-more">
          + {hiddenDeposits.length} more ·{' '}
          {btc(sum(hiddenDeposits.map(([, detail]) => detail.amount)))}
        </div>
      )}
    </>
  )
}

/** Everything the tooltip abbreviates: both lists whole, each scrolling on
 * its own so a long one cannot bury the other, and nothing shortened. */
function LinkDetails({
  link,
  kindOf,
  addressOf,
}: {
  link: LayoutLink
  kindOf: KindOf
  addressOf: AddressOf
}) {
  const { origins, deposits } = summarise(link, kindOf)
  const value = link.value ?? 1

  return (
    <>
      <h2>{btc(link.value ?? 0)}</h2>
      <dl className="detail-head">
        <dt>from</dt>
        <dd>{endAddress(link.source)}</dd>
        <dt>to</dt>
        <dd>{endAddress(link.target)}</dd>
        <dt>event</dt>
        <dd>{link.event_id}</dd>
        {link.stop !== null && (
          <>
            <dt>stopped</dt>
            <dd>{link.stop}</dd>
          </>
        )}
      </dl>

      <div className="detail-lists">
        <section>
          <h3>from ({origins.length})</h3>
          <ul>
            {origins.map(([key, amount]) => (
              <li key={key}>
                <span className="id">{originName(key, addressOf)}</span>
                <span className="dim">
                  {((amount / value) * 100).toFixed(1)}% · {btc(amount)}
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section>
          <h3>deposits ({deposits.length})</h3>
          <ul>
            {deposits.map(([via_tx, detail]) => (
              <li key={via_tx}>
                <span className="id">{via_tx}</span>
                <span className="dim">
                  {utc(detail.block_timestamp)} · {btc(detail.amount)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </>
  )
}
