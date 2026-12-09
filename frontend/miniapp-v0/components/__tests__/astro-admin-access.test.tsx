import '@testing-library/jest-dom'
import { fireEvent, render, screen } from '@testing-library/react'
import { useApp } from '@/lib/app-context'
import { ASTRO_TAB_ID, effectiveTabId, isAstroVisible } from '@/lib/astro-access'
import { PARTNER_TAB_ID } from '@/lib/partner-navigation'
import { AppTabBar, TabNav } from '../tab-nav'

jest.mock('@/lib/account-platform', () => ({ currentAccountPlatform: () => 'telegram' }))

jest.mock('@/lib/app-context', () => ({ useApp: jest.fn() }))

const mockedUseApp = jest.mocked(useApp)

function renderNavigation(isAdmin: boolean, mode: 'live' | 'locked' = 'live') {
  const setActiveTab = jest.fn()
  mockedUseApp.mockReturnValue({
    state: { mode, user: { isAdmin } },
    activeTab: 0,
    setActiveTab,
  } as unknown as ReturnType<typeof useApp>)
  render(<TabNav />)
  return setActiveTab
}

describe('Astro administrator-only preview', () => {
  afterEach(() => jest.clearAllMocks())

  it('does not show Astro for a regular Telegram user and opens Partners', () => {
    const setActiveTab = renderNavigation(false)
    expect(screen.queryByRole('button', { name: 'Астро' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Motion' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Партнёры' }))
    expect(setActiveTab).toHaveBeenCalledWith(PARTNER_TAB_ID)
  })

  it('shows Astro independently of Partners for an authenticated admin', () => {
    const setActiveTab = renderNavigation(true)
    expect(screen.queryByRole('button', { name: 'Motion' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Астро' }))
    expect(setActiveTab).toHaveBeenCalledWith(ASTRO_TAB_ID)
  })

  it('does not expose Astro through the VK shared tab bar even with admin flag', () => {
    render(<AppTabBar activeTab={0} onTabChange={jest.fn()} isVk astroVisible />)
    expect(screen.queryByRole('button', { name: 'Астро' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Motion' })).not.toBeInTheDocument()
  })

  it('does not expose Astro during locked/bootstrap state', () => {
    renderNavigation(true, 'locked')
    expect(screen.queryByRole('button', { name: 'Астро' })).not.toBeInTheDocument()
  })

  it('denies an injected Astro tab id after privilege loss', () => {
    const ordinary = { mode: 'live' as const, user: { isAdmin: false } }
    const admin = { mode: 'live' as const, user: { isAdmin: true } }
    const lockedAdmin = { mode: 'locked' as const, user: { isAdmin: true } }
    expect(isAstroVisible(ordinary)).toBe(false)
    expect(isAstroVisible(undefined)).toBe(false)
    expect(effectiveTabId(ASTRO_TAB_ID, undefined)).toBe(0)
    expect(isAstroVisible(admin)).toBe(true)
    expect(isAstroVisible(lockedAdmin)).toBe(false)
    expect(effectiveTabId(ASTRO_TAB_ID, ordinary)).toBe(0)
    expect(effectiveTabId(ASTRO_TAB_ID, admin)).toBe(ASTRO_TAB_ID)
    expect(effectiveTabId(ASTRO_TAB_ID, lockedAdmin)).toBe(0)
    expect(effectiveTabId(3, ordinary)).toBe(3)
  })
})


it('opens the Astro tab for a live regular viewer only when the server grants facts access', () => {
  const viewer = { mode: 'live' as const, user: { isAdmin: false, astroFactsEnabled: true } }
  expect(isAstroVisible(viewer)).toBe(true)
  expect(effectiveTabId(ASTRO_TAB_ID, viewer)).toBe(ASTRO_TAB_ID)
  expect(isAstroVisible({ ...viewer, mode: 'locked' })).toBe(false)
})


it('preserves Partners in the public navigation and opens Astro independently', () => {
  const onTabChange = jest.fn()
  render(<AppTabBar activeTab={0} onTabChange={onTabChange} isVk={false} astroVisible astroPublic />)
  expect(screen.getByRole('button', { name: 'Партнёры' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Астро' }))
  expect(onTabChange).toHaveBeenCalledWith(ASTRO_TAB_ID)
})
