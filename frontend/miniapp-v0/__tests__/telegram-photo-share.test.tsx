import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { TelegramPhotoShare } from '@/components/telegram-photo-share'
import { getStartParamFallback, prepareTelegramPhotoShare } from '@/lib/api'

jest.mock('@/lib/api', () => ({ getStartParamFallback: jest.fn(), prepareTelegramPhotoShare: jest.fn() }))

const original = window.Telegram
const token = 'a'.repeat(32)
afterEach(() => {
  jest.resetAllMocks()
  window.Telegram = original
})

test('asks the user to confirm through the native Telegram dialog, never auto-sends', async () => {
  jest.mocked(getStartParamFallback).mockReturnValue('sharephoto_' + token)
  jest.mocked(prepareTelegramPhotoShare).mockResolvedValue('prepared')
  const share = jest.fn()
  window.Telegram = { WebApp: { isVersionAtLeast: () => true, shareMessage: share } }
  render(<TelegramPhotoShare />)
  expect(prepareTelegramPhotoShare).not.toHaveBeenCalled()
  fireEvent.click(await screen.findByRole('button', { name: 'Выбрать чат или канал' }))
  await waitFor(() => expect(share).toHaveBeenCalledWith('prepared', expect.any(Function)))
  expect(prepareTelegramPhotoShare).toHaveBeenCalledWith(token)
})

test('unsupported Telegram shows an honest update message, not a bare URL fallback', async () => {
  jest.mocked(getStartParamFallback).mockReturnValue('sharephoto_' + token)
  window.Telegram = { WebApp: { isVersionAtLeast: () => false } }
  render(<TelegramPhotoShare />)
  expect(await screen.findByRole('status')).toHaveTextContent('обновлённом приложении Telegram')
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  expect(prepareTelegramPhotoShare).not.toHaveBeenCalled()
})
