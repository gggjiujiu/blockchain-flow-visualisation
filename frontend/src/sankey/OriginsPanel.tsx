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
import { bySize } from './origins'
import { btc, shortId } from '../format'

interface Props {
  /** Colours and rankings for the whole query. */
  palette: Palette
  /** Names for the ids, from the whole query. */
  naming: Naming
}

/** A mint is the one origin that is not anybody, so it is named for what
 * it is rather than by an address nobody can look up. */
const name = (id: string, naming: Naming): string =>
  naming.isMint(id) ? '⛏ mint' : naming.address(id)

/** "1 BTC to 10 BTC" and so on, written from the power of ten it starts
 * at. */
const bandLabel = (exponent: number): string =>
  `${btc(10 ** exponent * 1e8)} to ${btc(10 ** (exponent + 1) * 1e8)}`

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
  const greyedTotal = greyed.reduce((sum, [, amount]) => sum + amount, 0)
  const bands = bySize(palette.ranked)

  return (
    <>
      <div className="origins">
        <span className="status">Origins</span>
        <button type="button" className="origins-open" onClick={() => setOpen(true)}>
          All origins ({palette.ranked.length}) ▸
        </button>
      </div>

      <ul className="legend">
        {coloured.map(([key, total]) => (
          <li key={key}>
            <span className="swatch" style={{ background: palette.colours.get(key) }} />
            {naming.isMint(key) ? '⛏ mint' : shortId(naming.address(key))}{' '}
            <span className="dim">hop {naming.hop(key)}</span> · {btc(total)}
          </li>
        ))}
        {/* One row for everyone the palette ran out of colours for. They
            all share this grey, so naming them one by one would be a wall
            of identical swatches. */}
        {greyed.length > 0 && (
          <li>
            <span className="swatch" style={{ background: OTHER }} />
            other · {greyed.length} origins · {btc(greyedTotal)}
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
          <section>
            <h3>By size</h3>
            <ul>
              {bands.map((band) => (
                <li key={band.exponent}>
                  <span className="id">{bandLabel(band.exponent)}</span>
                  <span className="dim">
                    {band.count} · {btc(band.total)} ·{' '}
                    {((band.total / (palette.total || 1)) * 100).toFixed(1)}%
                  </span>
                </li>
              ))}
            </ul>
          </section>

          <section>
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
                  </span>
                  <span className="dim">
                    hop {naming.hop(key)} · {btc(amount)} ·{' '}
                    {((amount / (palette.total || 1)) * 100).toFixed(1)}%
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
