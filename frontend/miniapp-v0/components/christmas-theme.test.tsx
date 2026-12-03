import '@testing-library/jest-dom'
import { act, render, screen } from '@testing-library/react'
import { ChristmasMedia, ChristmasTheme } from './christmas-theme'

function renderTheme(enabled: boolean) {
  return <ChristmasTheme enabled={enabled}>
    <ChristmasMedia position="top" />
    <button type="button">Баланс</button>
    <ChristmasMedia position="bottom" />
  </ChristmasTheme>
}

describe('Christmas theme', () => {
  beforeEach(() => {
    jest.useFakeTimers()
  })
  afterEach(() => {
    jest.useRealTimers()
    jest.restoreAllMocks()
  })

  it('does not request seasonal assets when disabled and preserves the controls', () => {
    const { container } = render(renderTheme(false))
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('video')).toBeNull()
    expect(screen.getByRole('button', { name: 'Баланс' })).toBeEnabled()
  })

  it('offers static decorations when reduced motion is requested', () => {
    jest.spyOn(window, 'matchMedia').mockImplementation(query => ({
      matches: query === '(prefers-reduced-motion: reduce)',
      media: query,
      onchange: null,
      addListener: jest.fn(), removeListener: jest.fn(),
      addEventListener: jest.fn(), removeEventListener: jest.fn(),
      dispatchEvent: jest.fn(),
    }))
    const { container } = render(renderTheme(true))
    act(() => { jest.advanceTimersByTime(1000) })
    expect(container.querySelectorAll('img')).toHaveLength(2)
    expect(container.querySelector('video')).toBeNull()
    expect(screen.getByRole('button', { name: 'Баланс' })).toBeEnabled()
  })

  it('uses approved alpha-edged artwork with animated snow, no rectangular video', () => {
    jest.spyOn(window, 'matchMedia').mockImplementation(query => ({
      matches: false, media: query, onchange: null,
      addListener: jest.fn(), removeListener: jest.fn(),
      addEventListener: jest.fn(), removeEventListener: jest.fn(),
      dispatchEvent: jest.fn(),
    }))
    const { container, rerender } = render(renderTheme(true))
    act(() => { jest.advanceTimersByTime(1000) })
    expect(container.querySelector('video')).toBeNull()
    expect(container.querySelector('[data-christmas-motion]')).toHaveAttribute('data-christmas-motion', 'on')
    const images = Array.from(container.querySelectorAll('img'))
    expect(images).toHaveLength(2)
    expect(images[0]).toHaveAttribute('src', expect.stringContaining('reference-top.webp'))
    expect(images[1]).toHaveAttribute('src', expect.stringContaining('reference-bottom.webp'))
    rerender(renderTheme(false))
    expect(container.querySelector('video')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })
})
