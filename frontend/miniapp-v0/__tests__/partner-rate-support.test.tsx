import '@testing-library/jest-dom'
import { fireEvent, render, screen } from '@testing-library/react'
import { PartnerRateSupport } from '@/components/partner-rate-support'
import { useApp } from '@/lib/app-context'
import { mockAppState } from '@/lib/mock-data'

jest.mock('@/lib/app-context', () => ({ useApp: jest.fn() }))

const content = 'Хотите увеличить процент? Напишите в поддержку. Каждую заявку рассматриваем индивидуально.'
const originalTelegram = window.Telegram
const setContact = (supportContact: string) => jest.mocked(useApp).mockReturnValue({
  state: { ...mockAppState, user: { ...mockAppState.user, supportContact } },
} as ReturnType<typeof useApp>)

afterEach(() => {
  window.Telegram = originalTelegram
  jest.clearAllMocks()
})

test('links official configured support with native user-initiated Telegram navigation', () => {
  setContact(' @partner_fixture_support ')
  const openTelegramLink = jest.fn()
  window.Telegram = { WebApp: { openTelegramLink } }
  render(<PartnerRateSupport />)
  const link = screen.getByRole('link', { name: 'поддержку' })
  expect(link).toHaveAttribute('href', 'https://t.me/partner_fixture_support')
  expect(link.parentElement).toHaveTextContent(content)
  expect(openTelegramLink).not.toHaveBeenCalled()
  fireEvent.click(link)
  expect(openTelegramLink).toHaveBeenCalledWith('https://t.me/partner_fixture_support')
})

test('shows non-clickable copy when there is no verified Telegram handle', () => {
  setContact('https://unverified.example/support')
  render(<PartnerRateSupport />)
  expect(screen.getByText(content)).toBeInTheDocument()
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
})
