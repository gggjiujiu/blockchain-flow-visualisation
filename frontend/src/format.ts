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

export const shortId = (id: string): string =>
  id.length > 18 ? `${id.slice(0, 10)}…${id.slice(-4)}` : id

export const utc = (seconds: number): string =>
  new Date(seconds * 1000).toISOString().replace('T', ' ').slice(0, 19)

export const shortAddress = (address: string): string => {
  if (address === 'mint') return '⛏ mint'
  return address.length > 22
    ? `${address.slice(0, 14)}…${address.slice(-6)}`
    : address
}
