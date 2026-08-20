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
import { approx, btc, btcAmount, plain, shortId } from '../format'

interface Props {
  /** Colours and rankings for the whole query. */
  palette: Palette
  /** Names for the ids, from the whole query. */
  naming: Naming
}

/** A mint is the one origin that is not anybody, so it is named for what
 * it is rather than by an address nobody can look up. */
const name = (id: string, naming: Naming): string =>
  naming.isMint(id) ? '⛏ mint' : plain(naming.address(id))

/** "1 BTC to 10 BTC" and so on, written from the power of ten it starts
 * at. The exponent counts coins, and an amount counts millionths of a
 * satoshi, which is the fourteen the powers are shifted by. */
const bandLabel = (exponent: number): string =>
  `${btc(10n ** BigInt(exponent + 14))} to ${btc(10n ** BigInt(exponent + 15))}`

export default function OriginsPanel({ palette, naming }: Props) {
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
  const bands = bySize(palette.ranked)
  const addresses = byAddress(palette.ranked, naming.address, naming.hop)
  // A proportion is written to one decimal place, so turning the amounts
  // into numbers here costs nothing that reaches the page.
  const share = (amount: bigint) =>
    `${(palette.total === 0n ? 0 : (approx(amount) / approx(palette.total)) * 100).toFixed(1)}%`

  return (
    <>
      <div className="origins">
        <span className="status">Origins</span>
        <button type="button" className="origins-open" onClick={() => setOpen(true)}>
          All origins ({palette.ranked.length}) ▸
        </button>
        {/* The panel is too narrow for one row per origin, so a row takes
            two lines and these name them in the same shape. */}
        <span className="legend-head">address · hop</span>
        <span className="legend-head">amount (BTC) · share</span>
      </div>

      <ul className="legend">
        {coloured.map(([key, total]) => (
          <li key={key}>
            <span className="swatch" style={{ background: palette.colours.get(key) }} />
            <span className="legend-name">
              {naming.isMint(key) ? '⛏ mint' : shortId(naming.address(key))}
              <span className="dim"> · {naming.hop(key)}</span>
            </span>
            <span className="legend-figures">
              {btcAmount(total)} · {share(total)}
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
              {btcAmount(greyedTotal)} · {share(greyedTotal)}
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
          {palette.ranked.length} origins · {btc(palette.total)}
        </p>

        <div className="detail-lists">
          {/* The whole account first, across both columns, with the two
              ways of grouping it underneath. */}
          <section className="full">
            <h3>All origins ({palette.ranked.length})</h3>
            <ul>
              <li className="head">
                <span className="id">address</span>
                <span className="dim">hop · amount (BTC) · share</span>
              </li>
              {palette.ranked.map(([key, amount]) => (
                <li key={key}>
                  <span className="id">
                    <span
                      className="swatch"
                      style={{ background: palette.colours.get(key) }}
                    />
                    {name(key, naming)}
                  </span>
                  <span className="dim">
                    {naming.hop(key)} · {btcAmount(amount)} · {share(amount)}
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
                <span className="dim">origins · amount (BTC) · share</span>
              </li>
              {bands.map((band) => (
                <li key={band.exponent}>
                  <span className="id">{bandLabel(band.exponent)}</span>
                  <span className="dim">
                    {band.count} · {btcAmount(band.total)} · {share(band.total)}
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
                <span className="dim">at hops · amount (BTC) · share</span>
              </li>
              {addresses.map((entry) => (
                <li key={entry.address}>
                  <span className="id">{plain(entry.address)}</span>
                  <span className="dim">
                    {entry.hops.join(', ')} · {btcAmount(entry.total)} ·{' '}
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
