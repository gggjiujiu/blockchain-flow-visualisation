// Turning the raw values into what the picture shows.
//
// An amount is held as a whole number of millionths of the chain's
// smallest unit, in a BigInt. Two things force that shape. A token with
// 18 decimals runs past what a JavaScript number holds exactly, so the
// last digits of an ordinary transfer would be noise; and a share of a
// band can be a fraction of a smallest unit, being a ratio of one rather
// than an amount that ever moved by itself, so whole smallest units are
// not fine enough either. Millionths is what the backend sends, and
// BigInt keeps every digit of it.

/** Millionths of a smallest unit in one smallest unit. */
const MILLIONTHS = 1_000_000n

/** How many decimals one coin is divided into. Bitcoin's eight for now;
 * an ERC-20 token names its own and will pass it in. */
const DECIMALS = 8

/** An amount as it arrives from the backend: a decimal count of smallest
 * units, with up to six decimals. Read by moving the point rather than by
 * multiplying, since multiplying would mean going through a number first
 * and losing the digits this is here to keep. */
export const parseAmount = (text: string): bigint => {
  const [whole, fraction = ''] = text.split('.')
  return BigInt(whole + fraction.padEnd(6, '0').slice(0, 6))
}

/**
 * An amount in coins, trailing zeros trimmed: 24 BTC reads "24". For
 * lists whose column heading already names the unit.
 *
 * Anything below one smallest unit is reported as less than one rather
 * than rounded away, which would read as no money at all. Everything else
 * is cut at the last decimal the coin has, matching how the backend cut
 * it, so the parts of a band never add up past the band.
 */
export const btcAmount = (millionths: bigint, decimals: number = DECIMALS): string => {
  if (millionths > 0n && millionths < MILLIONTHS) {
    return `<0.${'0'.repeat(decimals - 1)}1`
  }
  const per = MILLIONTHS * 10n ** BigInt(decimals)
  const whole = millionths / per
  const rest = (millionths % per) / MILLIONTHS
  const fraction = rest.toString().padStart(decimals, '0').replace(/0+$/, '')
  return fraction === '' ? whole.toString() : `${whole}.${fraction}`
}

/** The same carrying its unit, for wherever nothing else names it. */
export const btc = (millionths: bigint): string => `${btcAmount(millionths)} BTC`

/** An amount as a number, for the geometry and the colours. Exactness is
 * pointless there: a band is a few hundred pixels wide however many
 * digits its amount has. Never use it for anything the reader reads. */
export const approx = (millionths: bigint): number => Number(millionths) / 1e6

/**
 * An address or transaction as it is worth reading: without the prefix
 * naming its chain.
 *
 * The data puts one in front of every id so that two chains can share a
 * table, but it is not part of what a block explorer would show, and the
 * picture is of one chain at a time anyway. Ids keep their prefix
 * everywhere else, being what identifies them.
 */
export const plain = (id: string): string => id.replace(/^\d+_/, '')

export const shortId = (id: string): string => {
  const text = plain(id)
  return text.length > 18 ? `${text.slice(0, 10)}…${text.slice(-4)}` : text
}

export const utc = (seconds: number): string =>
  new Date(seconds * 1000).toISOString().replace('T', ' ').slice(0, 19)

export const shortAddress = (address: string): string => {
  if (address === 'mint') return '⛏ mint'
  if (address === 'burn') return '🔥 burn'
  if (address === 'unrecorded') return '❓ unrecorded'
  const text = plain(address)
  return text.length > 22
    ? `${text.slice(0, 14)}…${text.slice(-6)}`
    : text
}
