import { uploadFile } from './api'

describe('Mini App video upload transport', () => {
  const xhrDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'XMLHttpRequest')
  const fetchDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'fetch')
  let fetchMock: jest.Mock

  beforeEach(() => {
    window.__BANANO_TG_INIT_DATA__ = 'fixture-auth'
    fetchMock = jest.fn(async () => ({
      status: 400,
      text: async () => JSON.stringify({ ok: false, error: 'Ошибка повторной отправки' }),
    }))
    Object.defineProperty(globalThis, 'fetch', { configurable: true, value: fetchMock })
  })

  afterEach(() => {
    delete window.__BANANO_TG_INIT_DATA__
    window.sessionStorage.clear()
    if (xhrDescriptor) Object.defineProperty(globalThis, 'XMLHttpRequest', xhrDescriptor)
    if (fetchDescriptor) Object.defineProperty(globalThis, 'fetch', fetchDescriptor)
    else Reflect.deleteProperty(globalThis, 'fetch')
  })

  function stubXhr(event: 'load' | 'error', status = 400) {
    Object.defineProperty(globalThis, 'XMLHttpRequest', { configurable: true, value: class {
      status = status
      responseText = JSON.stringify({ ok: false, error: 'Файл слишком большой' })
      onload?: () => void
      onerror?: () => void
      open() {}
      setRequestHeader() {}
      send() { this[event === 'load' ? 'onload' : 'onerror']?.() }
    } })
  }

  it.each([
    { kind: 'video_reference', mime: 'video/mp4', name: 'demo.mp4' },
    { kind: 'repeat_choice_image', mime: 'image/jpeg', name: 'choice.jpg' },
  ] as const)('does not retry a multipart HTTP rejection for $kind', async ({ kind, mime, name }) => {
    stubXhr('load')
    const file = new File(['bytes'], name, { type: mime })
    await expect(uploadFile(kind, file)).rejects.toThrow('Файл слишком большой')
    expect(fetchMock.mock.calls.every(([url]) => !new URL(String(url), 'https://example.test').pathname.endsWith('/upload'))).toBe(true)
  })

  it('does not re-encode a large video after a dropped connection', async () => {
    stubXhr('error')
    const video = new File([new Uint8Array(17 * 1024 * 1024)], 'demo.mp4', { type: 'video/mp4' })
    await expect(uploadFile('video_reference', video)).rejects.toThrow('Сеть оборвала загрузку')
    expect(fetchMock.mock.calls.every(([url]) => !new URL(String(url), 'https://example.test').pathname.endsWith('/upload'))).toBe(true)
  })

  it('keeps the JSON fallback for a small file when multipart fails at the transport', async () => {
    stubXhr('error')
    fetchMock.mockResolvedValue({
      status: 200,
      text: async () => JSON.stringify({ ok: true, url: '/uploads/demo.mp4', kind: 'video', filename: 'demo.mp4' }),
    })
    const video = new File(['video'], 'demo.mp4', { type: 'video/mp4' })
    await expect(uploadFile('video_reference', video)).resolves.toMatchObject({ url: '/uploads/demo.mp4' })
    expect(fetchMock.mock.calls.filter(([url]) => new URL(String(url), 'https://example.test').pathname.endsWith('/upload'))).toHaveLength(1)
  })
})
