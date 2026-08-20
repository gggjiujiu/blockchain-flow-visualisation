// Turning the raw values into what the picture shows.

/** One satoshi, the smallest amount the chain can name. */
const SMALLEST = '0.00000001'

/**
 * Satoshi to BTC, trailing zeros trimmed: 2400000000 -> "24". For lists
 * whose column heading already names the unit.
 *
 * A share of a band can be a fraction of a satoshi, being a ratio of one
 * rather than an amount that ever moved by itself. Rounding those to zero
 * would read as no money at all, so they are reported as less than the
 * smallest amount there is.
 *
 * The zeros are trimmed off the text rather than by turning it back into
 * a number, which writes anything below a millionth in exponent form: ten
 * satoshi would read as 1e-7.
 */
export const btcAmount = (satoshi: number): string => {
  if (satoshi > 0 && satoshi < 1) return `<${SMALLEST}`
  return (satoshi / 1e8).toFixed(8).replace(/0+$/, '').replace(/\.$/, '')
}

/** The same carrying its unit, for wherever nothing else names it. */
export const btc = (satoshi: number): string => `${btcAmount(satoshi)} BTC`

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
