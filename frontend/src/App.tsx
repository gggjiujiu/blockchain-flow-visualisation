import { useCallback, useEffect, useMemo, useState } from 'react'
import './App.css'
import Hint from './Hint'
import Sankey from './sankey/Sankey'
import { aggregate } from './sankey/aggregate'
import OriginsPanel from './sankey/OriginsPanel'
import StopsPanel from './sankey/StopsPanel'
import { buildPalette, naming } from './sankey/colour'
import { stopTotals } from './sankey/stops'
import { fullAddress, parseAmount, plain, shortAddress } from './format'
import {
  applyAppearance,
  rememberAppearance,
  storedAppearance,
  watchSystem,
  type Appearance,
} from './theme'
import {
  EMPTY_PARAMS,
  type QueryParams,
  type QueryResult,
  type WireGraph,
} from './types'

// A chain carrying more than one token needs the query to name which one,
// since an address holds a separate balance in each and they are traced
// separately. Bitcoin has only its own coin, so asking would be noise.
//
// unitLabel is what the form calls the amounts it asks for, which it has
// to say before a query has run and there is an answer to read it from.
// A named token is one nothing here knows the divisions of, so what is
// typed is counted in its smallest unit.
//
// seedExample shows the shape of an address on that chain, the two being
// nothing alike to look at.
const CHAINS = [
  {
    id: 'bitcoin',
    label: 'Bitcoin',
    multiToken: false,
    unitLabel: 'BTC',
    seedExample: '1KPTdMB6P7H3yc...',
  },
  {
    id: 'ethereum',
    label: 'Ethereum',
    multiToken: true,
    unitLabel: 'smallest unit',
    seedExample: '0x201d38287aa29bdb...',
  },
]

// What the back end caps a counterparty's passbook at when the form
// leaves the field blank. Shown so the reader knows what blank means; the
// number that decides anything is the back end's own.
const DEFAULT_PASSBOOK_CAP = '100000'

// Which of the deposits an address was holding paid for a spend. The
// backend has the same list; these are the names it answers to.
const METHODS = [
  { id: 'fifo', label: 'FIFO' },
  { id: 'lifo', label: 'LIFO' },
  { id: 'haircut', label: 'Haircut' },
]

/** The submitted query lives in the address bar, so it survives a reload,
 * can be shared as a link, and the back button walks the history of
 * queries for free. */
function paramsFromUrl(): QueryParams {
  const search = new URLSearchParams(window.location.search)
  const params = { ...EMPTY_PARAMS }
  for (const key of Object.keys(params) as (keyof QueryParams)[]) {
    const value = search.get(key)
    if (value !== null) params[key] = value
  }
  return params
}

/** Blank fields are left out, so the backend applies its own defaults
 * rather than being handed an empty string to parse. */
function searchFromParams(params: QueryParams): URLSearchParams {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== '') search.set(key, value)
  }
  return search
}

// Nothing here sorts what comes back. The answer arrives in a settled
// order, which matters because the drawing reads that order when it
// decides which node sits above which, and the roll-up reads it when it
// has to choose between bands of equal size. Keeping the rule in one
// place, at the end that defines what a band is, is what stops the two
// ends from drifting apart.
async function fetchQuery(params: QueryParams): Promise<QueryResult> {
  const response = await fetch(`/api/query?${searchFromParams(params)}`)
  const body = await response.json()
  if (!response.ok) {
    throw new Error(body.detail ?? `request failed with ${response.status}`)
  }
  return readAmounts(body as WireGraph)
}

/** What a response without a unit is read as. The mock files were written
 * before the field existed and every one of them is Bitcoin. */
const BITCOIN_UNIT = { decimals: 8, symbol: 'BTC' }

/** Amounts arrive as text and become BigInts here, in one place, so that
 * nothing downstream has to remember which form it is holding. */
function readAmounts(graph: WireGraph): QueryResult {
  return {
    ...graph,
    unit: graph.unit ?? BITCOIN_UNIT,
    links: graph.links.map((link) => ({
      ...link,
      value: parseAmount(link.value),
      stops: link.stops.map((stop) => ({ ...stop, amount: parseAmount(stop.amount) })),
      details: link.details.map((detail) => ({
        ...detail,
        amount: parseAmount(detail.amount),
      })),
      origins: link.origins.map((origin) => ({
        ...origin,
        amount: parseAmount(origin.amount),
      })),
    })),
  }
}

export default function App() {
  const [form, setForm] = useState<QueryParams>(paramsFromUrl)
  const [result, setResult] = useState<QueryResult | null>(null)
  const [ran, setRan] = useState<QueryParams | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  // How many bands one node shows within one event on one side before the
  // rest are rolled into a single bundle. What to show is decided here and
  // the picture is handed the result, so the counts below can say what is
  // on screen. The number belongs to the reader and outlives a query; the
  // bundles opened under it belong to one picture drawn one way, so both a
  // new query and a new number clear them.
  const [limit, setLimit] = useState(10)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  // Counts queries rather than naming them, so that running the same one
  // again still counts as starting over. See where it is used below.
  const [runId, setRunId] = useState(0)

  // Light or dark, or whatever the system says. main.tsx has already put
  // the stored choice in place, so this only has to keep up with changes:
  // the reader's, and the system's while the reader defers to it.
  const [appearance, setAppearance] = useState<Appearance>(storedAppearance)
  useEffect(() => {
    applyAppearance(appearance)
    rememberAppearance(appearance)
    return watchSystem(appearance)
  }, [appearance])

  const run = useCallback(async (params: QueryParams) => {
    setLoading(true)
    setError(null)
    // What the picture below is of, which is not what the form says: the
    // form can be edited without running it again.
    setRan(params)
    // A new query is a new picture, and nothing about how the last one was
    // being looked at carries over. Opened bundles name groups of the graph
    // being replaced, and the chart below starts over for the same reason.
    setExpanded(new Set())
    setRunId((n) => n + 1)
    try {
      setResult(await fetchQuery(params))
    } catch (e) {
      setResult(null)
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [])

  // On arrival, and whenever the back button moves us, the address bar is
  // the query: read it and run what it says.
  useEffect(() => {
    const load = () => {
      const params = paramsFromUrl()
      setForm(params)
      if (params.address !== '') void run(params)
    }
    load()
    window.addEventListener('popstate', load)
    return () => window.removeEventListener('popstate', load)
  }, [run])

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    // Written on submit only, so typing does not fill the history.
    window.history.pushState(null, '', `?${searchFromParams(form)}`)
    void run(form)
  }

  const shown = useMemo(
    () => (result === null ? null : aggregate(result.nodes, result.links, limit, expanded)),
    [result, limit, expanded],
  )

  // Names and colours both come from the whole answer, never from what is
  // drawn: an origin can sit behind a rolled-up band and still have to be
  // named and coloured wherever it is listed.
  const names = useMemo(() => (result === null ? null : naming(result.nodes)), [result])
  const palette = useMemo(
    () => (result === null || names === null ? null : buildPalette(result.links, names)),
    [result, names],
  )
  const stops = useMemo(() => (result === null ? null : stopTotals(result.links)), [result])

  const toggleBundle = (groupKey: string) => {
    const next = new Set(expanded)
    if (!next.delete(groupKey)) next.add(groupKey)
    setExpanded(next)
  }

  const chosenChain = CHAINS.find((chain) => chain.id === form.chain)
  const multiToken = chosenChain?.multiToken
  const unitLabel = chosenChain?.unitLabel ?? 'BTC'
  const seedExample = chosenChain?.seedExample ?? ''

  const field = (key: keyof QueryParams) => ({
    value: form[key],
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
      setForm({ ...form, [key]: e.target.value }),
  })

  return (
    <div className="app">
      <Panel side="left" title="Query">
        <h1>Flow trace</h1>

        <form onSubmit={submit}>
        <label>
          Chain
          <select {...field('chain')}>
            {CHAINS.map((chain) => (
              <option key={chain.id} value={chain.id}>
                {chain.label}
              </option>
            ))}
          </select>
        </label>

        {/* No option is selected to begin with, so the reader has to pick
            one. Which deposits a spend draws on decides where the money
            appears to have come from, and the form should not answer that
            for them. */}
        <label>
          Method
          <select {...field('method')} required>
            <option value="" disabled>
              Choose…
            </option>
            {METHODS.map((method) => (
              <option key={method.id} value={method.id}>
                {method.label}
              </option>
            ))}
          </select>
        </label>

        <label className="wide">
          Seed address
          <input {...field('address')} placeholder={seedExample} required />
        </label>

        {multiToken && (
          <label className="wide">
            Token contract
            {/* Plain, like the seed address: the backend puts the chain in
                front and lowers the case, so a checksummed address pasted
                from a block explorer works as it is. */}
            <input
              {...field('token')}
              placeholder="0xa74476443119a942de498590fe1f2454d7d4ac0d"
              required
            />
          </label>
        )}

        <label>
          Window start
          <input type="date" {...field('window_start')} required />
        </label>

        <label>
          Window end
          <input type="date" {...field('window_end')} />
        </label>

        <label>
          Hops upstream
          <input type="number" min="0" {...field('max_in_hops')} />
        </label>

        <label>
          Hops downstream
          <input type="number" min="0" {...field('max_out_hops')} />
        </label>

        <label>
          Min amount ({unitLabel})
          {/* step="any" allows decimals. Without it the browser rejects
              0.01. The value is sent unchanged; the back end scales it by
              whatever the queried token divides into. */}
          <input type="number" min="0" step="any" {...field('min_amount')} />
        </label>

        <label>
          <span>
            Max passbook rows
            <Hint text={
              "An address with a longer passbook than this is drawn as an " +
              `endpoint, not traced into. Blank uses ${DEFAULT_PASSBOOK_CAP}.`
            } />
          </span>
          {/* Blank is not sent at all, so the back end applies its own cap
              rather than being handed a number the form made up. */}
          <input
            type="number"
            min="1"
            placeholder={DEFAULT_PASSBOOK_CAP}
            {...field('max_passbook_rows')}
          />
        </label>

          <button type="submit" disabled={loading}>
            {loading ? 'Tracing...' : 'Trace'}
          </button>
        </form>

        {/* Beside the button that caused it, rather than out on the stage:
            an error is about what was asked for. */}
        {error !== null && <p className="error">{error}</p>}
      </Panel>

      <main className="stage">
        {result !== null && shown !== null && palette !== null && names !== null && (
          /* An empty answer is not a failure, so it is said plainly rather
             than as a warning. It talks about the query and not about the
             address, because with both hop counts at 0 the address may
             well be busy and we simply asked for nothing. */
          result.links.length === 0 ? (
            <p className="empty">This query has nothing to draw.</p>
          ) : (
            /* A changed key makes React drop the old chart and build a new
               one, which is how its own state starts fresh: the pinned
               highlight holds an event id, and left alone it would survive
               into a graph that has no such event, where it dims every
               band as not-the-chosen-one. Clearing that one field by hand
               would work today and break again the day the chart remembers
               something else. */
            <Sankey
              key={runId}
              nodes={shown.nodes}
              links={shown.links}
              palette={palette}
              naming={names}
              unit={result.unit}
              onOpenBundle={toggleBundle}
            />
          )
        )}
      </main>

      <Panel side="right" title="Picture">
        {/* Above everything else, since it is worth reaching before a query
            has been run and it says nothing about the picture below. */}
        <label className="stacked">
          <span className="section">Appearance</span>
          <select
            value={appearance}
            onChange={(e) => setAppearance(e.target.value as Appearance)}
          >
            <option value="system">System</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </label>

        {result !== null && shown !== null && (
          <>
            {/* The query this picture answers, spelled out beside it. The
                form is not enough: it can be edited without running again,
                and two methods of one address look alike side by side. */}
            {ran !== null && (
              <>
                <p className="section">Query</p>
                <dl className="ran">
                  <dt>Method</dt>
                  <dd>{METHODS.find((m) => m.id === ran.method)?.label ?? ran.method}</dd>
                  <dt>Seed</dt>
                  <dd className="breakable">{shortAddress(ran.address)}</dd>
                  {/* The one place the unit is named, now that the columns
                      of figures do not repeat it. A token nothing knows the
                      symbol of is named by its contract instead. */}
                  <dt>Token</dt>
                  <dd className="breakable">
                    {result.unit.symbol ?? shortAddress(ran.token)}
                  </dd>
                  <dt>From</dt>
                  <dd>{ran.window_start}</dd>
                  <dt>To</dt>
                  <dd>{ran.window_end || 'the end of the data'}</dd>
                  <dt>Hops</dt>
                  <dd>{ran.max_in_hops} in · {ran.max_out_hops} out</dd>
                  <dt>Min amount</dt>
                  <dd>{ran.min_amount} {result.unit.symbol ?? 'smallest units'}</dd>
                  <dt>Passbook cap</dt>
                  <dd>{ran.max_passbook_rows || DEFAULT_PASSBOOK_CAP} rows</dd>
                  {/* How long the query itself took, which belongs to the
                      run rather than to how much of it ends up drawn. */}
                  <dt>Elapsed</dt>
                  <dd>{result.elapsed_ms} ms</dd>
                </dl>
              </>
            )}

            {/* How big the query's answer is, and how much of it is on
                screen: the roll-up can leave most of it out. */}
            <p className="section">Graph size</p>
            <p className="figures">
              Original: {result.nodes.length} nodes · {result.links.length} links
            </p>
            <p className="figures">
              Shown: {shown.nodes.length} nodes · {shown.links.length} links
            </p>

            {/* Named for node and event together because that is the unit
                the ranking works on. Calling it per node would understate
                it: a node caught up in three events shows up to three
                times this many. */}
            <label className="stacked">
              <span className="section">
                Bands per node &amp; event
                <Hint text={
                  "Each node shows at most this many bands per side per " +
                  "event. The rest roll into one band; right-click it to expand."
                } />
              </span>
              <input
                type="number"
                min="1"
                value={limit}
                // A new number is a new picture, opened bundles and all:
                // they were exceptions to the old one, and carrying them
                // over would mean coming back to a number and finding
                // something other than what it draws. The bundles they
                // opened return to the chart, so nothing is lost but the
                // clicks.
                onChange={(e) => {
                  setLimit(Math.max(1, Number(e.target.value)))
                  setExpanded(new Set())
                }}
              />
            </label>

            {/* Opening a bundle removes the very band that was clicked, so
                the picture holds nothing to click a second time. The way
                back is listed here instead, which also answers what has
                been opened at all: the chart alone does not say. */}
            {shown.opened.length > 0 && (
              <div className="opened">
                <span className="section">Opened</span>
                {shown.opened.map((group) => (
                  <button
                    key={group.groupKey}
                    type="button"
                    onClick={() => toggleBundle(group.groupKey)}
                    title={`${fullAddress(group.address)} · event ${plain(group.eventId)}`}
                  >
                    {group.inward ? 'into' : 'out of'}{' '}
                    {shortAddress(group.address)} · {group.hiding} more ✕
                  </button>
                ))}
                {shown.opened.length > 1 && (
                  <button type="button" onClick={() => setExpanded(new Set())}>
                    Collapse all
                  </button>
                )}
              </div>
            )}

            {/* Why the answer ends where it does, which is a fact about the
                query rather than about the roll-up: a band that was rolled
                up still stopped for the reason it stopped for. */}
            {stops !== null && <StopsPanel stops={stops} unit={result.unit} />}

            {palette !== null && names !== null && (
              <OriginsPanel palette={palette} naming={names} unit={result.unit} />
            )}
          </>
        )}
      </Panel>
    </div>
  )
}

/** One of the two side panels, which fold away when the picture wants the
 * room. Folded is a passing preference, not part of the query, so it stays
 * out of the address bar. */
function Panel({
  side,
  title,
  children,
}: {
  side: 'left' | 'right'
  title: string
  children: React.ReactNode
}) {
  const [open, setOpen] = useState(true)
  const arrow = (side === 'left') === open ? '‹' : '›'

  return (
    <aside className={`panel ${side}${open ? '' : ' folded'}`}>
      <button
        type="button"
        className="panel-fold"
        onClick={() => setOpen(!open)}
        title={open ? `Hide ${title.toLowerCase()}` : `Show ${title.toLowerCase()}`}
      >
        {arrow}
      </button>
      {open && <div className="panel-body">{children}</div>}
    </aside>
  )
}
