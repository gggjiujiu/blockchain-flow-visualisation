// What /api/query returns, mirroring the dataclasses in backend/sankey.
//
// On the wire an amount is decimal text counted in the chain's smallest
// unit, because a token with 18 decimals runs past what a JSON number can
// hold exactly. Reading the response turns each one into a BigInt of
// millionths of that unit, which is what the types below carry and what
// every sum is done in.

/** The unit the amounts are in. Both fields are null when the token is
 * unknown, and the amounts are then shown as raw smallest units. */
export interface Unit {
  decimals: number | null
  symbol: string | null
}

/** What a label service knows an address as. `concepts` is what kind of
 * thing it is, as the taxonomy names it, and can hold "unknown", which
 * says nothing and is not worth showing. */
export interface Label {
  name: string
  concepts: string[]
}

export interface Node {
  id: string
  address: string
  hop: number
  /** "seed", "mint", "burn", "unrecorded", or "address" */
  kind: string
  /** null when nothing is known about the address, and always null for
   * the kinds that are not addresses. Optional only because the older
   * mock files were written before it existed. */
  label?: Label | null
}

/** One deposit inside a band, listed in its tooltip. */
export interface LinkDetail {
  via_tx: string
  amount: bigint
  block_timestamp: number
}

/** How much of a band started at one origin node. */
export interface LinkOrigin {
  origin: string
  amount: bigint
}

/** One reason a band was not followed further: how much of it stopped for
 * that reason, and how many leads went unopened. */
export interface LinkStop {
  reason: string
  amount: bigint
  count: number
}

export interface Link {
  source: string
  target: string
  value: bigint
  event_id: string
  hop: number
  /** Why the outer end was not followed, one entry per reason, empty when
   * it was followed. */
  stops: LinkStop[]
  details: LinkDetail[]
  origins: LinkOrigin[]
}

export interface QueryResult {
  nodes: Node[]
  links: Link[]
  unit: Unit
  elapsed_ms: number
}

/** The same graph as it arrives, with every amount still text. unit is
 * optional only because the mock files were written before it existed. */
export interface WireGraph {
  nodes: Node[]
  links: (Omit<Link, 'value' | 'stops' | 'details' | 'origins'> & {
    value: string
    stops: (Omit<LinkStop, 'amount'> & { amount: string })[]
    details: (Omit<LinkDetail, 'amount'> & { amount: string })[]
    origins: (Omit<LinkOrigin, 'amount'> & { amount: string })[]
  })[]
  unit?: Unit
  elapsed_ms: number
}

/** The form's fields, which are also the query parameters and the URL. */
export interface QueryParams {
  chain: string
  address: string
  token: string
  method: string
  window_start: string
  window_end: string
  max_in_hops: string
  max_out_hops: string
  min_amount: string
  max_passbook_rows: string
}

/** method starts empty on purpose. Which deposits a spend draws on decides
 * where the money appears to have come from, so it is a choice the reader
 * makes rather than one the form makes quietly on their behalf. */
export const EMPTY_PARAMS: QueryParams = {
  chain: 'bitcoin',
  address: '',
  token: '',
  method: '',
  window_start: '',
  window_end: '',
  max_in_hops: '1',
  max_out_hops: '1',
  min_amount: '0',
  // Left blank so the back end applies its own cap, which is the one
  // place that number lives.
  max_passbook_rows: '',
}
