/** Validate an executable link without rebuilding its server-owned query string. */
export function isNavigableShareLink(value: string): boolean {
  if (!value || /[\u0000-\u0020\u007f\\]/.test(value)) return false
  try {
    const parsed = new URL(value)
    return (parsed.protocol === 'https:' || parsed.protocol === 'http:')
      && Boolean(parsed.hostname) && !parsed.username && !parsed.password
  } catch {
    return false
  }
}

/** Same synchronous bridge pattern as the bot-start gate; false keeps anchor fallback. */
export function tryOpenTelegramShareLink(value: string): boolean {
  if (!isNavigableShareLink(value) || typeof window === 'undefined') return false
  // Telegram's bundled SDK accepts only t.me; other HTTP(S) links stay native.
  if (new URL(value).hostname !== 't.me') return false
  try {
    const webApp = window.Telegram?.WebApp
    if (!webApp?.openTelegramLink) return false
    webApp.openTelegramLink(value)
    return true
  } catch {
    // A missing/unsupported native bridge must not make the link a dead control.
    return false
  }
}

/** Construct the current platform's share-sheet link without changing the deep link. */
export function platformForwardLink(value: string, platform: 'telegram' | 'vk', text = ''): string | null {
  if (!isNavigableShareLink(value)) return null
  const encoded = encodeURIComponent(value)
  return platform === 'vk'
    ? `https://vk.com/share.php?url=${encoded}`
    : `https://t.me/share/url?url=${encoded}${text ? `&text=${encodeURIComponent(text)}` : ''}`
}

/** Backward-compatible Telegram helper for callers outside the shared Mini App UI. */
export function telegramForwardLink(value: string): string | null {
  return platformForwardLink(value, 'telegram')
}
