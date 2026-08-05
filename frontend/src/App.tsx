import { useCallback, useEffect, useState } from 'react'
import './App.css'
import { EMPTY_PARAMS, type QueryParams, type QueryResult } from './types'

// Ethereum is in the chain registry but its ledger is not built yet, so
// the option is shown and disabled rather than hidden: the plan stays
// visible, and it becomes selectable the day the data is there.
const CHAINS = [
  { id: 'bitcoin', label: 'Bitcoin', available: true },
  { id: 'ethereum', label: 'Ethereum', available: false },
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

async function fetchQuery(params: QueryParams): Promise<QueryResult> {
  const response = await fetch(`/api/query?${searchFromParams(params)}`)
  const body = await response.json()
  if (!response.ok) {
    throw new Error(body.detail ?? `request failed with ${response.status}`)
  }
  return body
}

export default function App() {
  const [form, setForm] = useState<QueryParams>(paramsFromUrl)
  const [result, setResult] = useState<QueryResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const run = useCallback(async (params: QueryParams) => {
    setLoading(true)
    setError(null)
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

  const field = (key: keyof QueryParams) => ({
    value: form[key],
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
      setForm({ ...form, [key]: e.target.value }),
  })

  return (
    <main>
      <h1>Flow trace</h1>

      <form onSubmit={submit}>
        <label>
          Chain
          <select {...field('chain')}>
            {CHAINS.map((chain) => (
              <option key={chain.id} value={chain.id} disabled={!chain.available}>
                {chain.label}
                {chain.available ? '' : ' (not loaded yet)'}
              </option>
            ))}
          </select>
        </label>

        <label className="wide">
          Seed address
          <input {...field('address')} placeholder="0_1kptdmb..." required />
        </label>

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
          Min amount (satoshi)
          <input type="number" min="0" {...field('min_amount')} />
        </label>

        <button type="submit" disabled={loading}>
          {loading ? 'Tracing...' : 'Trace'}
        </button>
      </form>

      {error !== null && <p className="error">{error}</p>}

      {result !== null && (
        <section>
          <p className="status">
            {result.nodes.length} nodes · {result.links.length} links ·{' '}
            {result.elapsed_ms} ms
          </p>

          {result.warnings.length > 0 && (
            <div className="warning">
              <strong>The picture does not add up</strong>
              <ul>
                {result.warnings.map((message) => (
                  <li key={message}>{message}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Raw for now. Drawing the Sankey is the next step. */}
          <pre>{JSON.stringify(result, null, 2)}</pre>
        </section>
      )}
    </main>
  )
}
