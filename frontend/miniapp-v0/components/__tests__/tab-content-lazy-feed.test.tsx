import '@testing-library/jest-dom'
import { act, render, screen } from '@testing-library/react'
import type { ComponentType } from 'react'
import { useApp } from '@/lib/app-context'
import { TabContent } from '../tab-content'

const mockFeedModuleLoaded = jest.fn()
jest.mock('@/lib/app-context', () => ({ useApp: jest.fn() }))
jest.mock('@/lib/account-platform', () => ({ currentAccountPlatform: () => 'telegram' }))
jest.mock('../tabs/studio-tab', () => ({ StudioTab: () => <p>Studio visible</p> }))
jest.mock('../tabs/feed-tab', () => {
  mockFeedModuleLoaded()
  return { FeedTab: () => <p>Feed visible</p> }
})
jest.mock('framer-motion', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  motion: { div: ({ children }: { children: React.ReactNode }) => <div>{children}</div> },
}))
jest.mock('next/dynamic', () => (load: () => Promise<{ default: ComponentType }>) => {
  const React = jest.requireActual<typeof import('react')>('react')
  return function MockLazyTab() {
    const [Component, setComponent] = React.useState<ComponentType | null>(null)
    React.useEffect(() => {
      void load().then(module => setComponent(() => module.default))
    }, [])
    return Component ? <Component /> : null
  }
})

test('Studio does not request the Feed module; opening Feed still loads it', async () => {
  jest.useFakeTimers()
  try {
    const context = {
      activeTab: 0,
      setActiveTab: jest.fn(),
      state: { mode: 'live', user: { isAdmin: false } },
    } as unknown as ReturnType<typeof useApp>
    jest.mocked(useApp).mockReturnValue(context)
    const view = render(<TabContent />)
    expect(screen.getByText('Studio visible')).toBeVisible()
    await act(async () => { jest.advanceTimersByTime(1000) })
    expect(mockFeedModuleLoaded).not.toHaveBeenCalled()

    jest.mocked(useApp).mockReturnValue({ ...context, activeTab: 4 })
    await act(async () => view.rerender(<TabContent />))
    expect(mockFeedModuleLoaded).toHaveBeenCalledTimes(1)
    expect(screen.getByText('Feed visible')).toBeVisible()
  } finally { jest.useRealTimers() }
})
