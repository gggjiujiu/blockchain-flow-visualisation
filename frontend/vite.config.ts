import { readFileSync, readdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'

const MOCK_DIR = fileURLToPath(new URL('./mock', import.meta.url))

const fixtures = () =>
  readdirSync(MOCK_DIR)
    .filter((name) => name.endsWith('.json'))
    .map((name) => name.replace(/\.json$/, ''))

/**
 * Answers /api/query from a file instead of the backend, so the picture can
 * be worked on without waiting on a real query and with graphs the loaded
 * data cannot produce. The seed address names the file: type `blend` to get
 * `mock/blend.json`.
 *
 * The application is not told about any of this. It still fetches the same
 * URL and still goes through its loading and error paths, so what is being
 * looked at is the real code.
 */
function mockApi(): Plugin {
  return {
    name: 'mock-api',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (req.url === undefined || !req.url.startsWith('/api/query')) return next()

        const name = new URL(req.url, 'http://mock').searchParams.get('address') ?? ''
        res.setHeader('Content-Type', 'application/json')
        // Matched against the directory rather than read straight from the
        // parameter, so a seed address cannot name a file elsewhere.
        if (!fixtures().includes(name)) {
          res.statusCode = 400
          res.end(JSON.stringify({ detail: `no fixture named "${name}". have: ${fixtures().join(', ')}` }))
          return
        }
        res.end(readFileSync(`${MOCK_DIR}/${name}.json`, 'utf8'))
      })
    },
  }
}

// The front end always calls its own origin, and /api is forwarded from
// here to the backend. The browser never sees a second origin, so there is
// no CORS to configure, and only port 5173 needs forwarding over SSH.
// With MOCK=1 the forwarding is replaced by the fixtures above.
const mock = process.env.MOCK === '1'

export default defineConfig({
  plugins: [react(), ...(mock ? [mockApi()] : [])],
  server: {
    proxy: mock ? undefined : { '/api': 'http://localhost:8000' },
  },
})
