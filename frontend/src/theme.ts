// Which of the two palettes the page wears, and who decides it.
//
// The stylesheets carry one set of colours per scheme and switch on a
// data-theme attribute, so the decision is made here and only here: even
// "system" is resolved into a plain light or dark before it reaches the
// root element. That keeps the media query out of the stylesheets, where
// it would otherwise have to be repeated beside every colour that has a
// dark counterpart.

export type Appearance = 'system' | 'light' | 'dark'

const KEY = 'appearance'

const systemPrefersDark = (): MediaQueryList =>
  window.matchMedia('(prefers-color-scheme: dark)')

/** What the reader last chose, defaulting to following the system. */
export function storedAppearance(): Appearance {
  const saved = localStorage.getItem(KEY)
  return saved === 'light' || saved === 'dark' ? saved : 'system'
}

/** Resolve the choice and write it where the CSS reads it. Call this
 * before the first render, so the page never paints in one scheme and
 * then swaps to the other. */
export function applyAppearance(appearance: Appearance): void {
  document.documentElement.dataset.theme =
    appearance === 'system'
      ? systemPrefersDark().matches
        ? 'dark'
        : 'light'
      : appearance
}

/** Following the system is the default, so it is stored as the absence of
 * a choice rather than as one. */
export function rememberAppearance(appearance: Appearance): void {
  if (appearance === 'system') localStorage.removeItem(KEY)
  else localStorage.setItem(KEY, appearance)
}

/** Keep up with the system while it is the one deciding. Returns the way
 * to stop listening. */
export function watchSystem(appearance: Appearance): () => void {
  const media = systemPrefersDark()
  const follow = () => applyAppearance(appearance)
  media.addEventListener('change', follow)
  return () => media.removeEventListener('change', follow)
}
