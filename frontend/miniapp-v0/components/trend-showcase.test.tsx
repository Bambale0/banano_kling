import '@testing-library/jest-dom'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { TrendShowcase } from './trend-showcase'
import type { ShowcaseCategory, ShowcaseTrend } from '@/lib/trend-catalog-api'

const original = '/uploads/feed/original.mp4'
const videoPoster = '/uploads/trend-previews/catalog/poster.jpg'
const imageOriginal = '/uploads/refs/image/example.png'
const imageThumbnail = '/uploads/trend-previews/catalog/image.jpg'

function trend(id: number, previewUrl: string, posterUrl?: string): ShowcaseTrend {
  return {
    id, title: 'Тестовый тренд ' + id, description: '',
    preview_url: previewUrl,
    preview_poster_url: posterUrl || null,
    category: /\.mp4$/.test(previewUrl) ? 'video' : 'photo',
    generation_settings: { preview_type: /\.mp4$/.test(previewUrl) ? 'video' : 'image' },
    tags: ['trend'], repeat_cost: 0,
  } as unknown as ShowcaseTrend
}

function show(item: ShowcaseTrend) {
  const categories: ShowcaseCategory[] = [{
    id: 1, title: 'Видео и фото', emoji: '', sort_order: 0, revision: 1,
    is_visible: true, total: 1, items: [item],
  }]
  return render(<TrendShowcase categories={categories}
    onRepeat={jest.fn()} onShare={jest.fn()} />)
}

describe('Trend showcase viewport loading', () => {
  it('never attaches a thumbnail URL before the tile enters the viewport', () => {
    const originalObserver = global.IntersectionObserver
    let enterViewport: (() => void) | undefined
    class TestObserver {
      private onChange: IntersectionObserverCallback
      constructor(callback: IntersectionObserverCallback) { this.onChange = callback }
      observe = jest.fn(() => {
        enterViewport = () => this.onChange([{ isIntersecting: true, intersectionRatio: 1 }] as IntersectionObserverEntry[], this as unknown as IntersectionObserver)
      })
      unobserve = jest.fn()
      disconnect = jest.fn()
      takeRecords = jest.fn(() => [])
    }
    Object.defineProperty(global, 'IntersectionObserver', { configurable: true, value: TestObserver })
    try {
      const { container } = show(trend(15, imageOriginal, imageThumbnail))
      const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 15' })
      expect(card.querySelector('img')).toBeNull()
      expect(enterViewport).toBeDefined()
      act(() => { enterViewport?.() })
      expect(card.querySelector('img')?.getAttribute('src')).toContain(imageThumbnail)
      expect(card.querySelector('img')?.getAttribute('loading')).toBe('eager')
      expect(container.querySelector('video')).toBeNull()
    } finally {
      Object.defineProperty(global, 'IntersectionObserver', { configurable: true, value: originalObserver })
    }
  })
})

describe('Trend showcase portrait 9:16 Telegram layout', () => {
  it('keeps the title fixed above an independently scrollable video and action region', () => {
    const portrait = {
      ...trend(25, original, videoPoster),
      title: 'Этот вайб 😍😍😍',
      generation_settings: { kind: 'video', ratio: '9:16', preview_type: 'video' },
    } as ShowcaseTrend
    show(portrait)
    fireEvent.click(screen.getByRole('button', { name: 'Открыть тренд Этот вайб 😍😍😍' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveClass('miniapp-trend-preview-dialog')
    const header = dialog.querySelector('[data-testid="trend-preview-header"]')
    const scroller = dialog.querySelector('[data-testid="trend-preview-scroll-region"]')
    expect(header).toContainElement(within(dialog).getByText('Этот вайб 😍😍😍'))
    expect(scroller).toContainElement(dialog.querySelector('video'))
    expect(scroller).toContainElement(screen.getByRole('button', { name: /Повторить/ }))
    expect(scroller).toContainElement(screen.getByRole('button', { name: 'Поделиться трендом' }))
    expect(scroller).toHaveClass('min-h-0', 'overflow-y-auto')
    expect(dialog.getElementsByTagName('video')[0]).toHaveClass('max-h-[52dvh]')
    expect(dialog.querySelector('[data-slot="dialog-close"]')).toBeInTheDocument()
  })
})

describe('Trend showcase S3 preview performance', () => {
  // The gallery assertions concern media after the card enters the viewport.
  // Jest's shared IntersectionObserver mock does not emit intersections.
  const originalObserver = global.IntersectionObserver
  beforeEach(() => {
    class VisibleObserver {
      private callback: IntersectionObserverCallback
      constructor(callback: IntersectionObserverCallback) { this.callback = callback }
      observe = jest.fn(() => {
        this.callback([{ isIntersecting: true, intersectionRatio: 1 }] as IntersectionObserverEntry[], this as unknown as IntersectionObserver)
      })
      unobserve = jest.fn()
      disconnect = jest.fn()
      takeRecords = jest.fn(() => [])
    }
    Object.defineProperty(global, 'IntersectionObserver', { configurable: true, value: VisibleObserver })
  })
  afterEach(() => {
    Object.defineProperty(global, 'IntersectionObserver', { configurable: true, value: originalObserver })
  })
  it('does not attach the original full MP4 to the scrolling grid', () => {
    const { container } = show(trend(1, original))
    expect(screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 1' })).toBeInTheDocument()
    expect(container.querySelector('video')).toBeNull()
    // No full video fetch until the user opens the card.
    fireEvent.click(screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 1' }))
    expect(screen.getByRole('dialog').querySelector('video')?.getAttribute('src'))
      .toContain('/uploads/feed/original.mp4#t=0.001')
  })

  it('renders a lightweight video poster without downloading a full MP4', () => {
    const { container } = show(trend(2, original, videoPoster))
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 2' })
    expect(card.querySelector('img')?.getAttribute('src')).toContain(videoPoster)
    expect(container.querySelector('video')).toBeNull()
  })

  it('plays the compact MP4 when the trend has no JPG cover, without using the original in the grid', () => {
    const play = jest.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue()
    const pause = jest.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
    const compact = '/uploads/trend-previews/live/' + 'b'.repeat(32) + '.mp4'
    const { unmount } = show({ ...trend(10, original), preview_video_url: compact })
    try {
      const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 10' })
      const video = card.querySelector('video')!
      expect(card.querySelector('img')).toBeNull()
      expect(video.src).toBe(new URL(compact + '#t=0.001', window.location.origin).href)
      expect(video).not.toHaveAttribute('poster')
      expect(video.muted).toBe(true)
      expect(video).toHaveClass('opacity-0')
      expect(play).toHaveBeenCalled()
      fireEvent.playing(video)
      expect(video).toHaveClass('opacity-100')
      fireEvent.error(video)
      expect(card.querySelector('video')).toBeNull()
      expect(card).toBeInTheDocument()
    } finally {
      unmount()
      play.mockRestore()
      pause.mockRestore()
    }
  })

  it('keeps the compact MP4 when its optional JPG fails to load', () => {
    const compact = '/uploads/trend-previews/live/' + 'c'.repeat(32) + '.mp4'
    show({ ...trend(11, original, videoPoster), preview_video_url: compact })
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 11' })
    const video = card.querySelector('video')!
    fireEvent.error(card.querySelector('img')!)
    expect(card.querySelector('img')).toBeNull()
    expect(card.querySelector('video')).toBe(video)
    expect(video).not.toHaveAttribute('poster')
    fireEvent.playing(video)
    expect(video).toHaveClass('opacity-100')
  })

  it('uses tiny image thumbnails in grid but original in full-screen dialog', () => {
    show(trend(3, imageOriginal, imageThumbnail))
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 3' })
    expect(card.querySelector('img')?.getAttribute('src')).toContain(imageThumbnail)
    fireEvent.click(card)
    expect(screen.getByRole('dialog').querySelector('img')?.getAttribute('src'))
      .toContain(imageOriginal)
  })

  it('recovers the original image if S3 thumbnail is missing', () => {
    show(trend(4, imageOriginal, imageThumbnail))
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 4' })
    const image = card.querySelector('img')!
    fireEvent.error(image)
    expect(card.querySelector('img')?.getAttribute('src')).toContain(imageOriginal)
  })


  it('keeps the JPG poster visible when a compact trend MP4 stalls, pauses or fails', () => {
    const compact = '/uploads/trend-previews/179526/abcdef1234567890abcdef12.mp4'
    const poster = '/uploads/trend-previews/179526/abcdef1234567890abcdef12.jpg'
    show(trend(9, compact, poster))
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 9' })
    const image = card.querySelector('img')
    const video = card.querySelector('video')
    expect(image?.getAttribute('src')).toContain(poster)
    expect(video).toBeInTheDocument()
    // The existing bug: an opaque video sits above the valid JPG before playback starts.
    expect(video).toHaveClass('opacity-0')
    fireEvent.playing(video!)
    expect(video).toHaveClass('opacity-100')
    fireEvent.pause(video!)
    expect(video).toHaveClass('opacity-0')
    fireEvent.error(video!)
    expect(card.querySelector('video')).toBeNull()
    expect(card.querySelector('img')).toBeInTheDocument()
  })

  it('animates only the durable short MP4 and opens the full original in the detail dialog', () => {
    const item: ShowcaseTrend = {
      ...trend(12, original, videoPoster),
      preview_video_url: '/uploads/trend-previews/live/' + 'a'.repeat(32) + '.mp4',
    }
    show(item)
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 12' })
    const live = card.querySelector('video')
    expect(live).toBeInTheDocument()
    expect(live?.getAttribute('src')).toContain('/uploads/trend-previews/live/')
    expect(live?.getAttribute('src')).not.toContain('/uploads/feed/original.mp4')
    expect(live).toHaveClass('opacity-0')
    fireEvent.playing(live!)
    expect(live).toHaveClass('opacity-100')
    fireEvent.error(live!)
    expect(card.querySelector('img')?.getAttribute('src')).toContain(videoPoster)
    fireEvent.click(card)
    expect(screen.getByRole('dialog').querySelector('video')?.getAttribute('src'))
      .toContain('/uploads/feed/original.mp4#t=0.001')
  })

  it('always uses same-origin poster even if a legacy API includes a signed URL', () => {
    const direct = 'https://s3.example.test/bucket/poster.jpg?X-Amz-Signature=temporary'
    const item = { ...trend(7, original, videoPoster), preview_poster_fast_url: direct }
    const { container } = show(item)
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 7' })
    const image = card.querySelector('img')!
    expect(image.getAttribute('src')).toContain(videoPoster)
    expect(image.getAttribute('src')).not.toContain('s3.example.test')
    expect(container.querySelector('video')).toBeNull()
  })

  it('never routes photo thumbnails through external S3 even with fast URL present', () => {
    const direct = 'https://s3.example.test/bucket/image.jpg?X-Amz-Signature=temporary'
    const item = { ...trend(8, imageOriginal, imageThumbnail), preview_poster_fast_url: direct }
    show(item)
    const card = screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 8' })
    expect(card.querySelector('img')?.getAttribute('src')).toContain(imageThumbnail)
    fireEvent.error(card.querySelector('img')!)
    expect(card.querySelector('img')?.getAttribute('src')).toContain(imageOriginal)
  })
})

it('opens on globally fresh trends and separately restores the curated category order', () => {
  const unrelated = trend(1, imageOriginal)
  const fresh = trend(5, original)
  const row = { emoji: '', sort_order: 0, revision: 1, is_visible: true, total: 1 }
  render(<TrendShowcase categories={[
    { ...row, id: 1, title: 'Подборка', items: [unrelated] },
    { ...row, id: 'recent', title: 'Сначала новые', items: [fresh] },
  ]} onRepeat={jest.fn()} onShare={jest.fn()} />)
  const recent = screen.getByRole('button', { name: 'Сначала новые' })
  const editorial = screen.getByRole('button', { name: 'Актуальные' })
  expect(recent).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 5' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Открыть тренд Тестовый тренд 1' })).toBeNull()
  fireEvent.click(editorial)
  expect(editorial).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: 'Открыть тренд Тестовый тренд 1' })).toBeVisible()
  fireEvent.click(recent)
  expect(screen.getByRole('button', { name: 'Все новые тренды' })).toBeVisible()
})
