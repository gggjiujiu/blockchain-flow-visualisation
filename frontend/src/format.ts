// Turning the raw values into what the picture shows.

/** Satoshi to BTC, trailing zeros trimmed: 2400000000 -> "24". For lists
 * whose column heading already names the unit. */
export const btcAmount = (satoshi: number): string =>
  `${parseFloat((satoshi / 1e8).toFixed(8))}`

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
