import '@testing-library/jest-dom'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { HeroHeader } from '@/components/hero-header'
import { useApp } from '@/lib/app-context'

jest.mock('@/lib/app-context', () => ({ useApp: jest.fn() }))
jest.mock('@/lib/web-payments', () => ({ isTelegramPaymentSurface: () => true }))
jest.mock('@/components/christmas-theme', () => ({
  ChristmasMedia: () => null, ChristmasGarland: () => null, ChristmasBow: () => null, ChristmasHat: () => null,
}))

test.each([0, 125, 100000])('shows a readable balance and opens the existing top-up for %s', credits => {
  const openBalance = jest.fn()
  jest.mocked(useApp).mockReturnValue({
    state: { user: { credits }, mode: 'live', lastSync: null, isLoading: false },
    refreshTasks: jest.fn(),
    openBalance,
  } as unknown as ReturnType<typeof useApp>)
  render(<HeroHeader />)
  const button = screen.getByRole('button', { name: /Баланс/ })
  expect(within(button).getByText('Баланс', { exact: true })).toBeVisible()
  expect(within(button).getByText(String(credits), { exact: true })).toBeVisible()
  fireEvent.click(button)
  expect(openBalance).toHaveBeenCalledTimes(1)
  expect(openBalance).toHaveBeenCalledWith()
  fireEvent.click(screen.getByRole('button', { name: 'Оплатить Stars' }))
  expect(openBalance).toHaveBeenLastCalledWith({ nativeStars: true })
})
