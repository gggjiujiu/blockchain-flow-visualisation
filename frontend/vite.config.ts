import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The front end always calls its own origin, and /api is forwarded from
// here to the backend. The browser never sees a second origin, so there is
// no CORS to configure, and only port 5173 needs forwarding over SSH.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
