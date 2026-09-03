// Where the money came from, and which colour says so.
//
// Both the key and the window below belong to the query, not to how much
// of it is currently drawn. Colours are handed out by the query's own
// ranking, so an address keeps one colour throughout, and the key that
// explains them holds still while the picture is rearranged.
//
// The alternative, a key listing only what is on screen, was tried and
// gave nothing back: it changed under the reader as bands were rolled up,
// and it could not even account for the picture honestly, since a
// rolled-up band still carries its origins and still shows their colours
// blended together while naming none of them.

import { useEffect, useRef, useState } from 'react'
import { OTHER, type Naming, type Palette } from './colour'
import { byAddress, bySize } from './origins'
import {
  addSeed,
  approx,
  amountText,
  amountWithUnit,
  fullAddress,
  labelLine,
  shortNode,
} from '../format'
import type { Unit } from '../types'

interface Props {
  /** Colours and rankings for the whole query. */
  palette: Palette
  /** Names for the ids, from the whole query. */
  naming: Naming
  /** What the amounts are counted in. */
  unit: Unit
}

/** An origin's address, marked as the seed when it is one. Address stays
 * primary throughout this panel; a label is always the line underneath. */
const name = (id: string, naming: Naming): string =>
  markedAddress(id, naming, fullAddress)

/** The same, cut to fit the panel's own narrow rows. */
const panelName = (id: string, naming: Naming): string =>
  markedAddress(id, naming, shortNode)

const markedAddress = (
  id: string, naming: Naming, format: (address: string) => string,
): string => {
  const node = naming.node(id)
  const address = format(naming.address(id))
  return node === undefined ? address : addSeed(node, address)
}

/** The same, for the "by address" list, which is keyed by the address
 * itself rather than by any one node reached at it. */
const addressName = (address: string, naming: Naming): string => {
  const node = naming.nodeOfAddress(address)
  const text = fullAddress(address)
  return node === undefined ? text : addSeed(node, text)
}

/** What an address is known as, on the line under it. Draws nothing
 * when nothing is known, which is most addresses. */
function Beneath({ line }: { line: string }) {
  return line === '' ? null : <div className="dim">{line}</div>
}

/** The same for the panel's own list, whose column is narrow enough that
 * a long line is cut rather than wrapped: rows of one height are what
 * make the list scannable, and the whole of it is in All origins. */
function LegendLabel({ line }: { line: string }) {
  return line === '' ? null : <span className="legend-label">{line}</span>
}

const SUPERSCRIPT = '⁰¹²³⁴⁵⁶⁷⁸⁹'

/** A power of ten as "10¹⁹". */
const power = (exponent: number): string =>
  `10${[...String(exponent)]
    .map((digit) => (digit === '-' ? '⁻' : SUPERSCRIPT[Number(digit)]))
    .join('')}`

/** The band an exponent stands for, as "1 BTC to 10 BTC".
 *
 * The exponent counts whole units and an amount counts millionths of a
 * smallest unit, which is what the powers are shifted by. Without a known
 * unit the numbers run to twenty digits, so the powers of ten are named
 * instead of written out. */
const bandLabel = (exponent: number, unit: Unit): string => {
  if (unit.decimals === null) return `${power(exponent)} to ${power(exponent + 1)}`
  const shift = BigInt(exponent + 6 + unit.decimals)
  return `${amountWithUnit(10n ** shift, unit)} to ${amountWithUnit(10n ** (shift + 1n), unit)}`
}

export default function OriginsPanel({ palette, naming, unit }: Props) {
  const [open, setOpen] = useState(false)
  const dialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (dialog === null) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  // Split by the colour each one was actually given rather than by rank:
  // a mint takes the reserved colour without spending a slot, so counting
  // places down the list would name the wrong ones.
  const coloured = palette.ranked.filter(([id]) => palette.colours.get(id) !== OTHER)
  const greyed = palette.ranked.filter(([id]) => palette.colours.get(id) === OTHER)
  const greyedTotal = greyed.reduce((sum, [, amount]) => sum + amount, 0n)
  const bands = bySize(palette.ranked, unit)
  const addresses = byAddress(palette.ranked, naming.address, naming.hop)
  // A proportion is written to one decimal place, so turning the amounts
  // into numbers here costs nothing that reaches the page.
  const share = (amount: bigint) =>
    `${(palette.total === 0n ? 0 : (approx(amount) / approx(palette.total)) * 100).toFixed(1)}%`

  return (
    <>
      <div className="origins">
        <span className="section">Origins</span>
        <button type="button" className="origins-open" onClick={() => setOpen(true)}>
          All origins ({palette.ranked.length}) ▸
        </button>
        {/* The panel is too narrow for one row per origin, so a row takes
            two lines and these name them in the same shape. */}
        <span className="legend-head">address · hop</span>
        <span className="legend-head">amount · share</span>
      </div>

      <ul className="legend">
        {coloured.map(([key, total]) => (
          <li key={key}>
            <span className="swatch" style={{ background: palette.colours.get(key) }} />
            <span className="legend-name">
              {panelName(key, naming)}
              <span className="dim"> · {naming.hop(key)}</span>
            </span>
            <LegendLabel line={labelLine(naming.node(key))} />
            <span className="legend-figures">
              {amountText(total, unit)} · {share(total)}
            </span>
          </li>
        ))}
        {/* One row for everyone the palette ran out of colours for. They
            all share this grey, so naming them one by one would be a wall
            of identical swatches. Its first line counts them instead of
            naming a hop, there being no one hop they all sit at. */}
        {greyed.length > 0 && (
          <li>
            <span className="swatch" style={{ background: OTHER }} />
            <span className="legend-name">
              other<span className="dim"> · {greyed.length} origins</span>
            </span>
            <span className="legend-figures">
              {amountText(greyedTotal, unit)} · {share(greyedTotal)}
            </span>
          </li>
        )}
      </ul>

      <dialog
        ref={dialogRef}
        className="detail"
        onClose={() => setOpen(false)}
        onClick={(event) => {
          if (event.target === dialogRef.current) setOpen(false)
        }}
      >
        <button type="button" className="detail-close" onClick={() => setOpen(false)}>
          ✕
        </button>
        <h2>Origins</h2>
        <p className="dim">
          {palette.ranked.length} origins · {amountWithUnit(palette.total, unit)}
        </p>

        <div className="detail-lists">
          {/* The whole account first, across both columns, with the two
              ways of grouping it underneath. */}
          <section className="full">
            <h3>All origins ({palette.ranked.length})</h3>
            <ul>
              <li className="head">
                <span className="id">address</span>
                <span className="dim">hop · amount · share</span>
              </li>
              {palette.ranked.map(([key, amount]) => (
                <li key={key}>
                  <span className="id">
                    <span
                      className="swatch"
                      style={{ background: palette.colours.get(key) }}
                    />
                    {name(key, naming)}
                    <Beneath line={labelLine(naming.node(key))} />
                  </span>
                  <span className="dim">
                    {naming.hop(key)} · {amountText(amount, unit)} · {share(amount)}
                  </span>
                </li>
              ))}
            </ul>
          </section>

          <section>
            <h3>By size</h3>
            <ul>
              <li className="head">
                <span className="id">size</span>
                <span className="dim">origins · amount · share</span>
              </li>
              {bands.map((band) => (
                <li key={band.exponent}>
                  <span className="id">{bandLabel(band.exponent, unit)}</span>
                  <span className="dim">
                    {band.count} · {amountText(band.total, unit)} · {share(band.total)}
                  </span>
                </li>
              ))}
            </ul>
          </section>

          {/* The same money counted by address rather than by node, for
              the question the picture cannot answer: how much came from
              this address, wherever the tracing reached it. The hops are
              named so a row that merged two of them can be found in the
              list above. No swatch, since such a row stands for two nodes
              with two colours. */}
          <section>
            <h3>By address ({addresses.length})</h3>
            <ul>
              <li className="head">
                <span className="id">address</span>
                <span className="dim">at hops · amount · share</span>
              </li>
              {addresses.map((entry) => (
                <li key={entry.address}>
                  <span className="id">
                    {addressName(entry.address, naming)}
                    <Beneath line={labelLine(naming.nodeOfAddress(entry.address))} />
                  </span>
                  <span className="dim">
                    {entry.hops.join(', ')} · {amountText(entry.total, unit)} ·{' '}
                    {share(entry.total)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </dialog>
    </>
  )
}
