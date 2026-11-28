/** Astro is enabled by the authenticated server capability. */
export const ASTRO_TAB_ID = 8

type AstroViewer = {
  mode: 'locked' | 'live'
  user: { isAdmin: boolean; astroEnabled?: boolean }
}

/** Trust the authenticated bootstrap role, never a browser flag or user-supplied id. */
export function isAstroVisible(viewer?: AstroViewer | null): boolean {
  return viewer?.mode === 'live' && (viewer?.user?.astroEnabled ?? viewer?.user?.isAdmin) === true
}

/** Fails closed even if a stale tab id was restored or dispatched programmatically. */
export function effectiveTabId(tabId: number, viewer?: AstroViewer | null): number {
  return tabId === ASTRO_TAB_ID && !isAstroVisible(viewer) ? 0 : tabId
}
