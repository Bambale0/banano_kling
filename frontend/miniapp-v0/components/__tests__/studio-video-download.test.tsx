import '@testing-library/jest-dom'
import { fireEvent, render, screen } from '@testing-library/react'
import { StudioVideoDownloadButton } from '../studio-video-download'

const browser_url = 'https://neuromixbot.com/api/media-download/clip.mp4'
const file_name = 'clip.mp4'
afterEach(() => { delete window.Telegram })

test('iPhone requests native save from the same Studio card with browser fallback on cancellation', () => {
  const native_url = browser_url + '?native=stream&expires=' + (Math.floor(Date.now() / 1000) + 60)
  const downloadFile = jest.fn((_file, callback) => callback(false))
  const openLink = jest.fn()
  window.Telegram = { WebApp: { platform: 'ios', isVersionAtLeast: () => true, downloadFile, openLink } }
  render(<StudioVideoDownloadButton download={{ browser_url, native_url, file_name }} />)
  fireEvent.click(screen.getByRole('link', { name: 'Скачать видео' }))
  expect(downloadFile).toHaveBeenCalledWith({ url: native_url, file_name }, expect.any(Function))
  expect(openLink).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('link', { name: 'Скачать через браузер' }))
  expect(openLink).toHaveBeenCalledWith(browser_url)
})

test('Safari keeps the actual attachment URL', () => {
  render(<StudioVideoDownloadButton download={{ browser_url }} />)
  expect(screen.getByRole('link', { name: 'Скачать видео' })).toHaveAttribute('href', browser_url)
})

test('an expired native link still downloads via the browser', () => {
  const downloadFile = jest.fn()
  const openLink = jest.fn()
  window.Telegram = { WebApp: { platform: 'ios', isVersionAtLeast: () => true, downloadFile, openLink } }
  render(<StudioVideoDownloadButton download={{ browser_url, native_url: browser_url + '?expires=1', file_name }} />)
  fireEvent.click(screen.getByRole('link', { name: 'Скачать видео' }))
  expect(downloadFile).not.toHaveBeenCalled()
  expect(openLink).toHaveBeenCalledWith(browser_url)
})
