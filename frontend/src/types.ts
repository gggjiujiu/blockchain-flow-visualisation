// What /api/query returns, mirroring the dataclasses in backend/sankey.
// Amounts are plain satoshi numbers; showing them as BTC is our job.

export interface Node {
  id: string
  address: string
  hop: number
  /** "seed", "mint", "burn", "unrecorded", or "address" */
  kind: string
}

/** One deposit inside a band, listed in its tooltip. */
export interface LinkDetail {
  via_tx: string
  amount: number
  block_timestamp: number
}

/** How much of a band started at one origin node. */
export interface LinkOrigin {
  origin: string
  amount: number
}

/** One reason a band was not followed further: how much of it stopped for
 * that reason, and how many leads went unopened. */
export interface LinkStop {
  reason: string
  amount: number
  count: number
}

export interface Link {
  source: string
  target: string
  value: number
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
}
