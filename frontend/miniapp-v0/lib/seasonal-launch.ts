// Public appearance only: never store identity, authentication or balance data.
export const SEASONAL_HINT_KEY = 'neuromix-seasonal-hint-v1'
export const SEASONAL_HINT_TTL_MS = 15 * 60 * 1000
const EVENT = 'neuromix-seasonal-change'

export const getServerSeasonalSnapshot = (): boolean | null => null

export function getSeasonalSnapshot(): boolean | null {
  if (typeof window === 'undefined') return null
  return window.__NEUROMIX_SEASONAL_THEME_VALUE__ ?? (window.__NEUROMIX_SEASONAL_THEME__ ? null : false)
}

export function subscribeSeasonal(notify: () => void): () => void {
  if (typeof window === 'undefined') return () => {}
  let active = true
  const settle = (value: boolean | null) => {
    if (!window.__NEUROMIX_SEASONAL_THEME_BOOTSTRAP__) {
      window.__NEUROMIX_SEASONAL_THEME_VALUE__ = value ?? window.__NEUROMIX_SEASONAL_THEME_VALUE__ ?? false
    }
    if (active) notify()
  }
  window.addEventListener(EVENT, notify)
  window.__NEUROMIX_SEASONAL_THEME__?.then(value => settle(value === true), () => settle(null))
  return () => {
    active = false
    window.removeEventListener(EVENT, notify)
  }
}

export function rememberSeasonalBootstrap(enabled: boolean): void {
  if (typeof window === 'undefined') return
  window.__NEUROMIX_SEASONAL_THEME_BOOTSTRAP__ = true
  window.__NEUROMIX_SEASONAL_THEME_VALUE__ = enabled
  try {
    if (enabled) localStorage.setItem(SEASONAL_HINT_KEY, JSON.stringify({ enabled: true, expiresAt: Date.now() + SEASONAL_HINT_TTL_MS }))
    else localStorage.removeItem(SEASONAL_HINT_KEY)
  } catch { /* private browsing and restricted WebViews must still work */ }
  window.dispatchEvent(new Event(EVENT))
}
