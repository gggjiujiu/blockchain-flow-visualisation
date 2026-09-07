import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  sankey,
  sankeyLinkHorizontal,
  type SankeyLink,
  type SankeyNode,
} from 'd3-sankey'
import { select } from 'd3-selection'
import { zoom, zoomIdentity, type ZoomBehavior, type ZoomTransform } from 'd3-zoom'
import { isOthers } from './aggregate'
import { descending } from './origins'
import { blend, type Naming, type Palette } from './colour'
import {
  approx,
  addSeed,
  amountText,
  amountWithUnit,
  fullAddress,
  labelLine,
  plain,
  shortId,
  shortName,
  shortNode,
  shownConcepts,
  utc,
} from '../format'
import type { Link, Node, Unit } from '../types'

// d3-sankey only computes: it annotates the data with coordinates and
// widths and never touches the DOM. Drawing from those numbers is React's
// job below, so the two never argue over the same elements.

const NODE_WIDTH = 14
// A row of the picture is one node's own height plus the gap below it.
// The first is what the layout has to share out among the bands, so it
// sets how thick they can be; the second is what keeps neighbours apart.
// Raising the gap does not thin the bands, since the height grows to keep
// each node its share; it only spreads them out and makes the drawing
// taller.
const NODE_SPACE = 20
const NODE_PADDING = 24
// The top margin also leaves room for the seed's label, which sits above
// its node rather than beside it.
const MARGIN = { top: 24, right: 250, bottom: 10, left: 250 }
// The least distance between one hop's column and the next, and how much
// of the picture's height a gap grows to when the picture is tall.
//
// A band is drawn as thick as the money it carries, so in a tall picture
// a large one is hundreds of units thick. Crossing a gap shorter than
// that, it is not read as a band going anywhere: it is a block sitting
// between two columns. Widening the gap with the height keeps a band
// longer than it is thick, which is what makes it look like a flow. Short
// pictures never reach the minimum and are laid out as they always were.
const MIN_COLUMN_GAP = 260
const COLUMN_GAP_OF_HEIGHT = 0.5
// Enough to work with before the first measurement of the canvas arrives.
const FALLBACK_VIEWPORT = { width: 900, height: 600 }
// Zoomed out past this, labels are a smear rather than words, so they are
// left out until there is room for them again.
const LABEL_SCALE = 0.4
const ZOOM_RANGE: [number, number] = [0.01, 8]
// A margin of the canvas left clear when fitting, so nothing sits against
// the edge.
const FIT_PADDING = 24

// What the layout is handed. It works in numbers, and a band's width is
// a few hundred pixels however many digits its amount has, so `value` is
// an approximation of the amount and `total` is the amount itself, which
// is what anything on screen is written from.
type LayoutInput = Omit<Link, 'value'> & { value: number; total: bigint }
type LayoutNode = SankeyNode<Node, LayoutInput>
type LayoutLink = SankeyLink<Node, LayoutInput>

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
  /** Names for node ids, covering the whole query. An origin can sit
   * behind a rolled-up band and still need naming in a band's list. */
  naming: Naming
  /** What the amounts are counted in. */
  unit: Unit
  /** Called when a rolled-up band is clicked, to open what it stands for. */
  onOpenBundle: (groupKey: string) => void
}

export default function Sankey({ nodes, links, palette, naming, unit, onOpenBundle }: Props) {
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
  const svgRef = useRef<SVGSVGElement>(null)
  // The band a right-click landed on, and where on the page it happened.
  // What can be done to a band does not fit on a tooltip that vanishes as
  // soon as it is approached, so it lives behind a menu instead.
  const [menu, setMenu] = useState<{ link: LayoutLink; x: number; y: number } | null>(null)
  // How much of the canvas there is to look through. The drawing has a
  // size of its own and does not care about this; only how much of it can
  // be seen at once depends on it.
  const [viewport, setViewport] = useState(FALLBACK_VIEWPORT)
  // Where the drawing currently sits under that window, and how far in.
  const [view, setView] = useState<ZoomTransform>(zoomIdentity)
  const zoomer = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null)

  useEffect(() => {
    const chart = chartRef.current
    if (chart === null) return
    const observer = new ResizeObserver(([entry]) => {
      setViewport({
        width: Math.round(entry.contentRect.width),
        height: Math.round(entry.contentRect.height),
      })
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
    const hops = nodes.map((node) => node.hop)
    const maxHop = Math.max(...hops)
    const columns = maxHop - Math.min(...hops) + 1

    // Nodes are spread across one column per hop, so the picture only has
    // to be as tall as its fullest column. Counting every node instead
    // would stack the columns as if they followed one another, and grow
    // the height several times over once there are a few hops.
    const perHop = new Map<number, number>()
    for (const node of nodes) {
      perHop.set(node.hop, (perHop.get(node.hop) ?? 0) + 1)
    }
    const fullest = Math.max(...perHop.values())

    // Both sizes come from the graph, never from the window, and neither
    // is capped: a drawing many screens across is ordinary here, and
    // reaching the rest of it is what the canvas is for. Capping the
    // height would only decide in advance how much detail zooming in is
    // ever allowed to reveal. Height first, since it is what the crowd of
    // nodes decides, and the width follows from it.
    const height = fullest * (NODE_SPACE + NODE_PADDING) + MARGIN.top + MARGIN.bottom
    const gap = Math.max(MIN_COLUMN_GAP, height * COLUMN_GAP_OF_HEIGHT)
    const width = MARGIN.left + gap * (columns - 1) + MARGIN.right

    // Hop decides the column: the seed (hop 0) in the middle, each hop
    // upstream one column to its left and each hop downstream one to its
    // right. Letting the layout work it out instead would put a payer we
    // simply stopped following in the leftmost column, as if it were a
    // source.
    const generator = sankey<Node, LayoutInput>()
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
      links: links.map((link) => ({
        ...link,
        value: approx(link.value),
        total: link.value,
      })),
    })

    // The layout adds up each node's own total, but in numbers. Adding it
    // up again here keeps the figure on a node's label exact, and it is
    // the same rule the layout uses: a node carries whatever is the larger
    // of what reaches it and what leaves it.
    const into = new Map<string, bigint>()
    const outOf = new Map<string, bigint>()
    for (const link of links) {
      outOf.set(link.source, (outOf.get(link.source) ?? 0n) + link.value)
      into.set(link.target, (into.get(link.target) ?? 0n) + link.value)
    }
    const totals = new Map<string, bigint>(
      nodes.map((node) => {
        const arrived = into.get(node.id) ?? 0n
        const left = outOf.get(node.id) ?? 0n
        return [node.id, arrived > left ? arrived : left]
      }),
    )

    return { ...graph, width, height, totals }
  }, [nodes, links])

  const path = sankeyLinkHorizontal<Node, LayoutInput>()
  // Held apart from the menu because narrowing does not survive into the
  // handler below, the menu being state rather than a local.
  const bundle = menu !== null && isOthers(menu.link) ? menu.link : null
  // Hover to follow a chain, click to keep it lit.
  const lit =
    hovered !== null && 'event_id' in hovered ? hovered.event_id : pinned

  // Wheel to zoom, drag to move. The transform is kept in state as well as
  // applied, because how thick a hairline has to be drawn depends on how
  // far in we are.
  useEffect(() => {
    const svg = svgRef.current
    if (svg === null) return
    const behaviour = zoom<SVGSVGElement, unknown>()
      .scaleExtent(ZOOM_RANGE)
      .on('zoom', (event) => setView(event.transform))
    select(svg).call(behaviour)
    zoomer.current = behaviour
    return () => {
      select(svg).on('.zoom', null)
      zoomer.current = null
    }
  }, [])

  /** The whole drawing in the window at once, centred. */
  const fit = useCallback(() => {
    const svg = svgRef.current
    const behaviour = zoomer.current
    if (svg === null || behaviour === null) return
    const scale = Math.min(
      (viewport.width - FIT_PADDING * 2) / layout.width,
      (viewport.height - FIT_PADDING * 2) / layout.height,
      1,
    )
    const k = Math.max(ZOOM_RANGE[0], scale)
    select(svg).call(
      behaviour.transform,
      zoomIdentity
        .translate(
          (viewport.width - layout.width * k) / 2,
          (viewport.height - layout.height * k) / 2,
        )
        .scale(k),
    )
  }, [layout, viewport])

  // Fitted when the drawing itself changes, and once the canvas has been
  // measured for the first time. Not when the window changes size: someone
  // looking closely at one corner should not be thrown back to the whole
  // picture because a side panel was folded away.
  const fitted = useRef(false)
  useEffect(() => {
    fitted.current = false
  }, [layout])
  useEffect(() => {
    if (fitted.current) return
    fitted.current = true
    fit()
  }, [fit])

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
      <button type="button" className="fit" onClick={fit}>
        Fit
      </button>
      <svg
        ref={svgRef}
        width={viewport.width}
        height={viewport.height}
        onMouseMove={moveTip}
      >
        <g transform={view.toString()}>
        <g>
          {layout.links.map((link, index) => (
            <path
              key={index}
              className={`link${lit !== null && link.event_id !== lit ? ' faded' : ''}`}
              d={path(link) ?? undefined}
              stroke={blend(link, palette)}
              // A band's width is its share of the money, which leaves the
              // small ones a hairline when amounts span orders of
              // magnitude. The floor is measured on the screen rather than
              // on the drawing, so a hairline stays visible however far
              // out we are, and stops being widened at all once there is
              // room for its true share. Once a chain is lit the question
              // is where it goes, not how much, so give it more to follow.
              strokeWidth={
                lit === link.event_id
                  ? Math.max(3 / view.k, link.width ?? 1)
                  : Math.max(1 / view.k, link.width ?? 1)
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
                className={node.label && node.kind !== 'seed' ? `${node.kind} labelled` : node.kind}
                fill={node.kind === 'mint' ? palette.colours.get('mint') : undefined}
                onMouseEnter={() => setHovered(node)}
                onMouseLeave={() => setHovered(null)}
              />
              {/* Labels point away from the picture so nothing overlaps the
                  bands. The seed has bands on both sides, so its label goes
                  above it. */}
              {view.k >= LABEL_SCALE && (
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
                  {shortName(node)}
                </text>
              )}
            </g>
          ))}
        </g>
        </g>
      </svg>

      <div ref={tipRef} className={`tip${hovered === null ? '' : ' visible'}`}>
        {hovered !== null &&
          ('event_id' in hovered ? (
            <LinkTip link={hovered} naming={naming} unit={unit} />
          ) : (
            <NodeTip node={hovered} total={layout.totals.get(hovered.id) ?? 0n} unit={unit} />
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
          {bundle !== null && (
            <button
              type="button"
              onClick={() => {
                onOpenBundle(bundle.groupKey)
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
          <LinkDetails link={detail} naming={naming} unit={unit} />
        )}
      </dialog>
    </div>
  )
}

function NodeTip({ node, total, unit }: { node: LayoutNode; total: bigint; unit: Unit }) {
  // With a name to show, the address moves below it: the name is what a
  // reader recognises, the address is what it actually is.
  const concepts = node.label == null ? [] : shownConcepts(node.label)
  return (
    <>
      <b>{addSeed(node, node.label == null ? fullAddress(node.address) : node.label.name)}</b>
      {node.label != null && <div className="dim">{fullAddress(node.address)}</div>}
      {concepts.length > 0 && <div className="dim">{concepts.join(' · ')}</div>}
      <div className="dim">
        hop {node.hop} · {amountWithUnit(total, unit)}
      </div>
    </>
  )
}

/** One transaction inside a band, with how many of the band's edges it
 * carried. Usually one; downstream a single spend can move two portions
 * that were traced separately, and then the stopped table's count reads
 * as more than there are transactions listed here. */
type Deposit = { block_timestamp: number; amount: bigint; edges: number }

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
 * each with a fraction of what it really carried.
 *
 * Origins add up per node, which is one address at one hop. The same
 * address two hops out is a second row, because the picture draws it as a
 * second block with a band of its own, and a list that quietly merged the
 * two would not answer for what is on screen.
 */
function summarise(link: LayoutLink) {
  const byTx = new Map<string, Deposit>()
  for (const detail of link.details) {
    const seen = byTx.get(detail.via_tx)
    byTx.set(detail.via_tx, {
      block_timestamp: detail.block_timestamp,
      amount: (seen?.amount ?? 0n) + detail.amount,
      edges: (seen?.edges ?? 0) + 1,
    })
  }

  const byOrigin = new Map<string, bigint>()
  for (const origin of link.origins) {
    byOrigin.set(origin.origin, (byOrigin.get(origin.origin) ?? 0n) + origin.amount)
  }

  return {
    origins: [...byOrigin].sort((a, b) => descending(a[1], b[1])),
    deposits: [...byTx].sort((a, b) => descending(a[1].amount, b[1].amount)),
  }
}

/** An origin's address, marked as the seed when it is one: address stays
 * primary here, unlike originShort below, where a label takes over. */
const originName = (id: string, naming: Naming): string => {
  const node = naming.node(id)
  const address = fullAddress(naming.address(id))
  return node === undefined ? address : addSeed(node, address)
}

/** What an origin is known as, under its address. Draws nothing when
 * nothing is known, which is most addresses. */
function OriginLabel({ id, naming }: { id: string; naming: Naming }) {
  const line = labelLine(naming.node(id))
  return line === '' ? null : <div className="dim">{line}</div>
}

/** An origin named for a tooltip row, which has four columns and no room
 * for both a name and an address. The name wins where there is one: the
 * address is a click away in the details. shortName itself marks the
 * seed, labelled or not. */
const originShort = (id: string, naming: Naming): string => {
  const node = naming.node(id)
  return node === undefined ? shortNode(naming.address(id)) : shortName(node)
}

/** The node at one end of a band, marked as the seed when it is one. The
 * layout replaces the ids it was given with the node objects themselves;
 * the seed can only ever arrive that way, an id never names it. */
const endAddress = (end: LayoutLink['source']): string => {
  const address = fullAddress(typeof end === 'object' ? (end as LayoutNode).address : String(end))
  return typeof end === 'object' ? addSeed(end as LayoutNode, address) : address
}

/** What one end of a band is known as, under the address itself. Draws
 * nothing when nothing is known, which is most addresses. */
function EndLabel({ end }: { end: LayoutLink['source'] }) {
  const line = typeof end === 'object' ? labelLine(end as LayoutNode) : ''
  return line === '' ? null : <div className="dim">{line}</div>
}

/** How much of a band one of its parts is. A proportion is written to one
 * decimal place, far coarser than anything a number loses, so this is one
 * of the few places an amount is allowed to become one. */
const shareOf = (amount: bigint, whole: bigint): string =>
  `${(whole === 0n ? 0 : (approx(amount) / approx(whole)) * 100).toFixed(1)}%`

function LinkTip({ link, naming, unit }: { link: LayoutLink; naming: Naming; unit: Unit }) {
  const { origins, deposits } = summarise(link)
  const share = (amount: bigint) => shareOf(amount, link.total)

  // What is left out is worth a line of its own: how many, and how much
  // they come to. Most of the time that total answers the question, and
  // when it does not the whole list is a right-click away.
  const hiddenStops = link.stops.slice(TIP_ROWS)
  const hiddenOrigins = origins.slice(TIP_ROWS)
  const hiddenDeposits = deposits.slice(TIP_ROWS)
  const sum = (amounts: bigint[]) => amounts.reduce((a, b) => a + b, 0n)

  return (
    <>
      <b>{amountWithUnit(link.total, unit)}</b>
      <div className="dim">event {shortId(link.event_id)}</div>

      {/* Every section is a heading, then its column names, then the rows,
          so the rows can be bare values with nothing repeated on each
          line. The names take a line of their own rather than sitting
          beside the heading: together they are wider than this box, and a
          list of names broken across two lines reads as gibberish. */}
      {link.stops.length > 0 && (
        <>
          <div className="tip-heading">stopped</div>
          <div className="tip-columns">
            reason · unfollowed edges · amount · share
          </div>
          {link.stops.slice(0, TIP_ROWS).map((stop) => (
            <div key={stop.reason}>
              {stop.reason}{' '}
              <span className="dim">
                · {stop.count} · {amountText(stop.amount, unit)} · {share(stop.amount)}
              </span>
            </div>
          ))}
          {hiddenStops.length > 0 && (
            <div className="tip-more">
              + {hiddenStops.length} more ·{' '}
              {amountText(sum(hiddenStops.map((stop) => stop.amount)), unit)} ·{' '}
              {share(sum(hiddenStops.map((stop) => stop.amount)))}
            </div>
          )}
        </>
      )}

      <div className="tip-heading">from ({origins.length})</div>
      <div className="tip-columns">address · hop · amount · share</div>
      {origins.slice(0, TIP_ROWS).map(([id, amount]) => (
        <div key={id}>
          {originShort(id, naming)}{' '}
          <span className="dim">
            · {naming.hop(id)} · {amountText(amount, unit)} · {share(amount)}
          </span>
        </div>
      ))}
      {hiddenOrigins.length > 0 && (
        <div className="tip-more">
          + {hiddenOrigins.length} more ·{' '}
          {amountText(sum(hiddenOrigins.map(([, amount]) => amount)), unit)} ·{' '}
          {share(sum(hiddenOrigins.map(([, amount]) => amount)))}
        </div>
      )}

      <div className="tip-heading">deposits ({deposits.length})</div>
      <div className="tip-columns">txid · edges · time · amount</div>
      {deposits.slice(0, TIP_ROWS).map(([via_tx, detail]) => (
        <div key={via_tx}>
          {shortId(via_tx)}{' '}
          <span className="dim">
            · {detail.edges} · {utc(detail.block_timestamp)} ·{' '}
            {amountText(detail.amount, unit)}
          </span>
        </div>
      ))}
      {hiddenDeposits.length > 0 && (
        <div className="tip-more">
          + {hiddenDeposits.length} more ·{' '}
          {amountText(sum(hiddenDeposits.map(([, detail]) => detail.amount)), unit)}
        </div>
      )}
    </>
  )
}

/** Everything the tooltip abbreviates: both lists whole, each scrolling on
 * its own so a long one cannot bury the other, and nothing shortened. */
function LinkDetails({ link, naming, unit }: { link: LayoutLink; naming: Naming; unit: Unit }) {
  const { origins, deposits } = summarise(link)
  const share = (amount: bigint) => shareOf(amount, link.total)

  return (
    <>
      <h2>{amountWithUnit(link.total, unit)}</h2>
      <dl className="detail-head">
        <dt>from</dt>
        <dd>
          {endAddress(link.source)}
          <EndLabel end={link.source} />
        </dd>
        <dt>to</dt>
        <dd>
          {endAddress(link.target)}
          <EndLabel end={link.target} />
        </dd>
        <dt>event</dt>
        <dd>{plain(link.event_id)}</dd>
      </dl>

      <div className="detail-lists">
        {link.stops.length > 0 && (
          <section className="detail-stops full">
            <h3>stopped</h3>
            <ul>
              <li className="head">
                <span className="id">reason</span>
                <span className="dim">unfollowed edges · amount · share</span>
              </li>
              {link.stops.map((stop) => (
                <li key={stop.reason}>
                  <span className="id">{stop.reason}</span>
                  <span className="dim">
                    {stop.count} · {amountText(stop.amount, unit)} ·{' '}
                    {share(stop.amount)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        <section>
          <h3>from ({origins.length})</h3>
          {/* Named columns, because a row carries four things and an
              address is long enough that the rest is easy to misread. */}
          <ul>
            <li className="head">
              <span className="id">address</span>
              <span className="dim">hop · amount · share</span>
            </li>
            {origins.map(([id, amount]) => (
              <li key={id}>
                <span className="id">
                  {originName(id, naming)}
                  <OriginLabel id={id} naming={naming} />
                </span>
                <span className="dim">
                  {naming.hop(id)} · {amountText(amount, unit)} ·{' '}
                  {share(amount)}
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section>
          <h3>deposits ({deposits.length})</h3>
          <ul>
            <li className="head">
              <span className="id">txid</span>
              <span className="dim">edges · time · amount</span>
            </li>
            {deposits.map(([via_tx, detail]) => (
              <li key={via_tx}>
                <span className="id">{plain(via_tx)}</span>
                <span className="dim">
                  {detail.edges} · {utc(detail.block_timestamp)} ·{' '}
                  {amountText(detail.amount, unit)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </>
  )
}
