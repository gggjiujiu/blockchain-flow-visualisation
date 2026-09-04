// Why the tracing stopped, one side at a time.
//
// The two sides are counted against different money, so each names its own
// total in its heading: a share is only readable against a base, and the
// seed's deposits and its spends are not the same amount. Upstream the
// reasons account for the whole of it; downstream what is left over is
// money nobody spent again, which is listed last so that side comes to
// the whole as well.
//
// Amounts here are cut to a few figures. A row is two lines in a narrow
// panel, and the exact amount, which on Bitcoin runs to eight decimals,
// wrapped every one of them; the shares are what the list is read for and
// the exact figures are on the bands themselves.

import Hint from '../Hint'
import { amountText, amountWithUnit, approx, roughAmount, roughWithUnit } from '../format'
import type { Stops, StopSide } from './stops'
import type { Unit } from '../types'

interface Props {
  /** Both sides of the whole query, not of what is currently drawn. */
  stops: Stops
  unit: Unit
}

const EDGE_HINT =
  'An edge represents one traced transfer of funds between two nodes.'

const REMAINDER_HINT =
  'No band follows this money: an address received it and had not spent ' +
  'it again by the time the window ended.'

/** The smallest share written out. Below this the figures say nothing a
 * reader would act on, and the exponents they would take to write are
 * harder to read than the fact that it is next to nothing. */
const SHARE_FLOOR = 0.0001

/** What stands in the edges column of a row that counts none: the
 * remainder is expansions that were never asked for, not ones refused. */
const NO_EDGES = '—'

export default function StopsPanel({ stops, unit }: Props) {
  if (stops.upstream === null && stops.downstream === null) return null

  return (
    <>
      <p className="section">
        Why tracing stopped
        <Hint text={EDGE_HINT} />
      </p>
      <Side side={stops.upstream} title="Upstream" lead="in" remainder="unaccounted"
            unit={unit} />
      <Side side={stops.downstream} title="Downstream" lead="out" remainder="still held"
            unit={unit} />
    </>
  )
}

/** One side, drawing nothing at all when the query left that side out.
 * lead says what its total is: money in, or money out. */
function Side({
  side,
  title,
  lead,
  remainder,
  unit,
}: {
  side: StopSide | null
  title: string
  lead: string
  remainder: string
  unit: Unit
}) {
  if (side === null) return null

  // A share is written to one decimal place, so turning the amounts into
  // numbers here costs nothing that reaches the page. Below a tenth of a
  // percent that place says nothing at all, and two rows a hundred times
  // apart would read alike, so a small share is written to two figures
  // instead. Smaller than the floor is written as under it, rather than
  // in exponents nobody reads at a glance.
  const share = (amount: bigint) => {
    const percent = side.total === 0n ? 0 : (approx(amount) / approx(side.total)) * 100
    if (percent >= 0.1) return `${percent.toFixed(1)}%`
    if (percent < SHARE_FLOOR) return percent === 0 ? '0.0%' : `<${SHARE_FLOOR}%`
    return `${percent.toPrecision(2)}%`
  }

  return (
    <>
      <p className="stops-side" title={amountWithUnit(side.total, unit)}>
        {title}
        <span className="stops-total"> · {lead} {roughWithUnit(side.total, unit)}</span>
      </p>
      {/* What the second line of every row below holds. Each side says it
          again rather than the section saying it once: the two sides are
          separate accounts, each with its own total, and a name that far
          from what it names is read as another row of figures. */}
      <p className="legend-head stops-columns">edges · amount · share</p>
      <ul className="stops">
        {side.rows.map((row) => (
          <li key={row.reason}>
            <span>{row.reason}</span>
            <span className="stops-figures" title={amountText(row.amount, unit)}>
              {row.edges} · {roughAmount(row.amount, unit)} · {share(row.amount)}
            </span>
          </li>
        ))}
        {/* Money with no reason to give, and no edges to count. */}
        {side.remainder > 0n && (
          <li>
            <span>
              {remainder}
              <Hint text={REMAINDER_HINT} />
            </span>
            <span className="stops-figures" title={amountText(side.remainder, unit)}>
              {NO_EDGES} · {roughAmount(side.remainder, unit)} · {share(side.remainder)}
            </span>
          </li>
        )}
      </ul>
    </>
  )
}
