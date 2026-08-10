import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { applyAppearance, storedAppearance } from './theme'

// Before the first paint, so the page never shows one scheme and then
// swaps to the other.
applyAppearance(storedAppearance())

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
