import '@testing-library/jest-dom'
import { render, screen, waitFor } from '@testing-library/react'
import { MiniAppLoader } from './mini-app-loader'

describe('seasonal loading screen', () => {
  afterEach(() => {
    delete window.__NEUROMIX_SEASONAL_THEME__
    delete window.__NEUROMIX_SEASONAL_THEME_VALUE__
    delete window.__NEUROMIX_SEASONAL_THEME_BOOTSTRAP__
    localStorage.removeItem('neuromix-seasonal-hint-v1')
  })

  it('renders the normal loader when the seasonal setting is off', () => {
    const { container } = render(<MiniAppLoader seasonal={false} />)
    expect(screen.getByText('Загружаем Mini App')).toBeInTheDocument()
    expect(container.querySelector('[data-christmas-splash]')).toBeNull()
  })

  it('shows the approved artwork and an indeterminate indicator before bootstrap', async () => {
    window.__NEUROMIX_SEASONAL_THEME__ = Promise.resolve(true)
    const { container } = render(<MiniAppLoader />)
    await waitFor(() => expect(container.querySelector('[data-christmas-splash]')).toBeInTheDocument())
    expect(screen.getByText('Загружаем магию NEUROMIX...')).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow')
    const image = container.querySelector('[data-christmas-splash] img')
    expect(container.querySelectorAll('[data-christmas-splash] img')).toHaveLength(1)
    expect(image).toHaveAttribute('src', expect.stringContaining('reference-splash.webp'))
    const source = container.querySelector('[data-christmas-splash] picture source')
    expect(source).toHaveAttribute('media', '(min-width: 640px) and (min-aspect-ratio: 1/1)')
    expect(source).toHaveAttribute('srcset', expect.stringContaining('reference-splash-landscape-center.webp'))
    expect(container.querySelector('.christmas-splash-landscape')).toBeInTheDocument()
  })

  it('never waits for the optional setting or blocks the normal loader on failure', async () => {
    window.__NEUROMIX_SEASONAL_THEME__ = Promise.reject(new Error('offline'))
    render(<MiniAppLoader />)
    await waitFor(() => expect(screen.getByText('Загружаем Mini App')).toBeInTheDocument())
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('keeps the confirmed festive screen through loader remount and a failed lookup', async () => {
    window.__NEUROMIX_SEASONAL_THEME_VALUE__ = true
    let reject!: (reason: Error) => void
    window.__NEUROMIX_SEASONAL_THEME__ = new Promise<boolean>((_, fail) => { reject = fail })
    const first = render(<MiniAppLoader />)
    expect(first.container.querySelector('[data-christmas-splash]')).toBeInTheDocument()
    first.unmount()
    const second = render(<MiniAppLoader />)
    expect(second.container.querySelector('[data-christmas-splash]')).toBeInTheDocument()
    reject(new Error('offline'))
    await waitFor(() => expect(second.container.querySelector('[data-christmas-splash]')).toBeInTheDocument())
    second.rerender(<MiniAppLoader seasonal={false} />)
    expect(second.container.querySelector('[data-christmas-splash]')).toBeNull()
  })
})
