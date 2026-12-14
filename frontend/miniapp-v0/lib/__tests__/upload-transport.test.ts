import { uploadFile } from '../api'
import { uploadTrendPreviewVideo } from '../wan3-prime-api'

describe('Mini App upload transport', () => {
  const originalFetch = global.fetch
  const originalXhr = global.XMLHttpRequest
  const originalUserAgent = navigator.userAgent

  afterEach(() => {
    window.sessionStorage.removeItem('banano:json-upload:image_reference')
    jest.useRealTimers()
    global.fetch = originalFetch
    global.XMLHttpRequest = originalXhr
    Object.defineProperty(navigator, 'userAgent', {
      configurable: true,
      value: originalUserAgent,
    })
    jest.restoreAllMocks()
  })

  it.each([
    [11, 'trend_video_preview', 'trend.mov', 'video/quicktime'],
    [20_589_712, 'trend_video_preview', 'trend.mov', 'video/quicktime'],
    [50 * 1024 * 1024, 'trend_video_preview', 'trend.mov', 'video/quicktime'],
    [17_461_338, 'image_reference', 'reference.jpg', 'image/jpeg'],
    [18_213_419, 'image_reference', 'reference.png', 'image/png'],
    [20 * 1024 * 1024, 'image_reference', 'reference.jpg', 'image/jpeg'],
  ] as const)(
    'uses JSON directly for %i bytes / %s in Telegram iOS WebView',
    async (size, kind, filename, contentType) => {
      Object.defineProperty(navigator, 'userAgent', {
        configurable: true,
        value:
          'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148',
      })
      Object.defineProperty(navigator, 'sendBeacon', {
        configurable: true,
        value: jest.fn(() => true),
      })

      const xhrConstructor = jest.fn(() => {
        throw new Error('multipart transport must not be attempted')
      })
      global.XMLHttpRequest = xhrConstructor as unknown as typeof XMLHttpRequest
      global.fetch = jest.fn(async () => ({
        status: 200,
        text: async () =>
          JSON.stringify({
            ok: true,
            url: 'https://example.test/trend.mov',
            kind: kind === 'image_reference' ? 'image' : 'video',
            filename,
          }),
      })) as unknown as typeof fetch

      // Override the reported size; this test exercises transport selection, not memory use.
      const file = new File(['fixture'], filename, { type: contentType })
      Object.defineProperty(file, 'size', { value: size })
      const uploaded = await uploadFile(kind, file)

      expect(uploaded.url).toBe('https://example.test/trend.mov')
      expect(xhrConstructor).not.toHaveBeenCalled()
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/upload'),
        expect.objectContaining({
          method: 'POST',
          headers: expect.objectContaining({
            'Content-Type': 'application/json',
          }),
        }),
      )
    },
  )

  it.each([
    ['iPhone', 'trend_video_preview', 50 * 1024 * 1024 + 1],
    ['iPhone', 'video_reference', 16 * 1024 * 1024 + 1],
    ['iPhone', 'image_reference', 20 * 1024 * 1024 + 1],
    ['Telegram-Android', 'image_reference', 16 * 1024 * 1024 + 1],
    ['Telegram-Android', 'trend_video_preview', 16 * 1024 * 1024 + 1],
    ['Desktop Chrome', 'trend_video_preview', 20_589_712],
  ] as const)('keeps multipart for %s / %s at %i bytes', async (ua, kind, size) => {
    Object.defineProperty(navigator, 'userAgent', { configurable: true, value: ua })
    Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: jest.fn(() => true) })
    const xhrConstructor = jest.fn(() => { throw new Error('multipart selected') })
    global.XMLHttpRequest = xhrConstructor as unknown as typeof XMLHttpRequest
    global.fetch = jest.fn() as typeof fetch
    const file = new File(['video-bytes'], 'trend.mp4', { type: 'video/mp4' })
    Object.defineProperty(file, 'size', { value: size })

    await expect(uploadFile(kind, file)).rejects.toThrow('multipart selected')
    expect(xhrConstructor).toHaveBeenCalledTimes(1)
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it.each([
    ['xhr', 'invalid_multipart', 11, true],
    ['fetch', 'invalid_multipart', 11, true],
    ['xhr', 'invalid_image', 11, false],
    ['fetch', 'invalid_image', 11, false],
    ['xhr', 'invalid_multipart', 21_387_890, true],
    ['fetch', 'invalid_multipart', 24 * 1024 * 1024, true],
    ['xhr', 'invalid_multipart', 24 * 1024 * 1024 + 1, false],
    ['fetch', 'invalid_image', 21_387_890, false],
  ] as const)('handles %s %s at %i bytes', async (transport, code, size, retry) => {
    const ua = size > 20 * 1024 * 1024 ? 'iPhone' : 'Desktop Chrome'
    Object.defineProperty(navigator, 'userAgent', { configurable: true, value: ua })
    Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: jest.fn(() => true) })
    const uploadIds: string[] = []
    const rejected = JSON.stringify({ ok: false, code, error: 'Ошибка загрузки' })
    const fetchMock = jest.fn(async (_url, init?: RequestInit) => {
      uploadIds.push(new URL(String(_url), 'https://example.test').searchParams.get('upload_id') || '')
      if (init?.body instanceof FormData) {
        return {
          ok: false,
          status: 400,
          headers: new Headers({ 'Content-Type': 'application/json' }),
          text: async () => rejected,
        }
      }
      expect(JSON.parse(String(init?.body))).toMatchObject({
        file_kind: 'image_reference',
        filename: 'reference.jpg',
        content_type: 'image/jpeg',
        data_base64: btoa('image-bytes'),
        reference_category_id: 'category-1',
      })
      return {
        status: 200,
        text: async () => JSON.stringify({
          ok: true, url: 'https://example.test/reference.jpg', kind: 'image', filename: 'reference.jpg',
        }),
      }
    })
    global.fetch = fetchMock as unknown as typeof fetch
    if (transport === 'xhr') {
      class RejectingXhr {
        status = 400
        responseText = rejected
        onload?: () => void

        open(_method: string, url: string) {
          uploadIds.push(new URL(url, 'https://example.test').searchParams.get('upload_id') || '')
        }
        setRequestHeader() {}
        send(body: FormData) {
          expect(body.get('file')).toBeInstanceOf(File)
          this.onload?.()
        }
      }
      global.XMLHttpRequest = RejectingXhr as unknown as typeof XMLHttpRequest
    } else {
      global.XMLHttpRequest = undefined as unknown as typeof XMLHttpRequest
    }

    const file = new File(['image-bytes'], 'reference.jpg', { type: 'image/jpeg' })
    Object.defineProperty(file, 'size', { value: size })
    const upload = uploadFile('image_reference', file, 'category-1')
    if (retry) {
      await expect(upload).resolves.toMatchObject({ url: 'https://example.test/reference.jpg' })
    } else {
      await expect(upload).rejects.toThrow('Ошибка загрузки')
    }
    expect(uploadIds).toHaveLength(retry ? 2 : 1)
    expect(uploadIds[0]).toMatch(/^[a-f0-9]{32}$/)
    expect(new Set(uploadIds).size).toBe(1)
    expect(fetchMock).toHaveBeenCalledTimes(Number(transport === 'fetch') + Number(retry))
    if (retry) {
      const next = new File(['image-bytes'], 'reference.jpg', { type: 'image/jpeg' })
      await uploadFile('image_reference', next, 'category-1')
      expect(uploadIds).toHaveLength(3)
      expect(uploadIds[2]).not.toBe(uploadIds[0])
      expect(fetchMock.mock.calls.at(-1)?.[1]?.body).toEqual(expect.any(String))
    } else {
      expect(window.sessionStorage.getItem('banano:json-upload:image_reference')).toBeNull()
    }
  })

  it('uses JSON directly for image references in Telegram Android WebView', async () => {
    Object.defineProperty(navigator, 'userAgent', {
      configurable: true,
      value:
        'Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Telegram-Android/12.9.2',
    })
    Object.defineProperty(navigator, 'sendBeacon', {
      configurable: true,
      value: jest.fn(() => true),
    })

    const xhrConstructor = jest.fn(() => {
      throw new Error('multipart transport must not be attempted')
    })
    global.XMLHttpRequest = xhrConstructor as unknown as typeof XMLHttpRequest
    global.fetch = jest.fn(async () => ({
      status: 200,
      text: async () =>
        JSON.stringify({
          ok: true,
          url: 'https://example.test/uploaded.jpg',
          kind: 'image',
          filename: 'reference.jpg',
        }),
    })) as unknown as typeof fetch

    const uploaded = await uploadFile(
      'image_reference',
      new File(['image-bytes'], 'reference.jpg', { type: 'image/jpeg' }),
    )

    expect(uploaded.url).toBe('https://example.test/uploaded.jpg')
    expect(xhrConstructor).not.toHaveBeenCalled()
    expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/upload'),
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          'Content-Type': 'application/json',
        }),
      }),
    )
  })

  it.each(['repeat_choice_image', 'seedance25_image_reference', 'seedance25_video_reference', 'seedance25_video_chunk'])(
    'avoids broken native multipart for %s in mobile WebViews', async (fileKind) => {
      Object.defineProperty(navigator, 'userAgent', { configurable: true,
        value: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) Mobile/15E148' })
      Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: jest.fn(() => true) })
      const xhrConstructor = jest.fn(() => { throw new Error('native multipart lost its file bytes') })
      global.XMLHttpRequest = xhrConstructor as unknown as typeof XMLHttpRequest
      let sent: Record<string, unknown> | undefined
      global.fetch = jest.fn(async (_url, options) => {
        sent = JSON.parse(String(options?.body))
        return { status: 200, text: async () => JSON.stringify({ ok: true,
          url: 'https://example.test/reference', kind: fileKind.includes('image') ? 'image' : 'video',
          filename: 'reference.bin' }) }
      }) as unknown as typeof fetch
      const uploaded = await uploadFile(fileKind as Parameters<typeof uploadFile>[0],
        new File(['exact-original-bytes'], 'reference.bin', { type: 'application/octet-stream' }))
      expect(uploaded.url).toBe('https://example.test/reference')
      expect(xhrConstructor).not.toHaveBeenCalled()
      expect(sent).toMatchObject({ file_kind: fileKind, data_base64: btoa('exact-original-bytes') })
    },
  )

  it('retries only the failed part of a trend video and finalizes once', async () => {
    Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: jest.fn(() => true) })
    const chunkSize = 1024 * 1024
    const file = new File([new Uint8Array(chunkSize * 2 + 3)], 'promo.mp4', { type: 'video/mp4' })
    const indices: number[] = []
    const sessions = new Set<string>()
    const progress: number[] = []
    let completed = 0
    let finalizationRequests = 0
    const fetchMock = jest.fn(async (url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body))
      sessions.add(body.upload_id)
      const json = (data: unknown) => ({ ok: true, status: 200, text: async () => JSON.stringify(data) })
      if (url.endsWith('/init')) {
        expect(body).toMatchObject({ kind: 'trend_video_preview', size: file.size })
        return json({ ok: true, upload_id: body.upload_id, chunk_size: chunkSize,
          retry_policy: { chunk_retries: 3, retry_delay_ms: 250, finalization_budget_ms: 360_000 } })
      }
      if (url.endsWith('/chunk')) {
        expect(body.total).toBe(3)
        expect(atob(body.chunk_base64).length).toBe(body.index === 2 ? 3 : chunkSize)
        const repeated = indices.includes(body.index)
        indices.push(body.index)
        if (body.index === 1 && !repeated) {
          return { ok: false, status: 524, text: async () => '<html>Timeout</html>' }
        }
        return json({ ok: true })
      }
      expect(url).toMatch(/\/upload\/complete$/)
      finalizationRequests += 1
      if (finalizationRequests === 1) {
        return { ok: false, status: 409, text: async () => JSON.stringify({ ok: false, code: 'upload_finalizing' }) }
      }
      completed += 1
      return json({ ok: true, url: 'https://example.test/preview.mp4', kind: 'video', filename: file.name })
    })
    global.fetch = fetchMock as unknown as typeof fetch

    const result = await uploadTrendPreviewVideo(file, undefined, (sent) => progress.push(sent))

    expect(result).toMatchObject({ url: 'https://example.test/preview.mp4', type: 'video' })
    expect(sessions.size).toBe(1)
    expect(indices).toEqual([0, 1, 1, 2])
    expect(progress).toEqual([0, chunkSize, chunkSize * 2, file.size])
    expect(finalizationRequests).toBe(2)
    expect(completed).toBe(1)
  })

  it('bounds JSON uploads even if the connection ignores cancellation', async () => {
    jest.useFakeTimers()
    Object.defineProperty(navigator, 'userAgent', { configurable: true, value: 'iPhone' })
    Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: jest.fn(() => true) })
    jest.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(function (this: FileReader) {
      Object.defineProperty(this, 'result', { value: 'data:image/jpeg;base64,Ynl0ZXM=' })
      this.onload?.({ target: this } as unknown as ProgressEvent<FileReader>)
    })
    global.fetch = jest.fn(() => new Promise(() => {})) as typeof fetch
    const upload = uploadFile('image_reference', new File(['bytes'], 'ref.jpg', { type: 'image/jpeg' }))
    const assertion = expect(upload).rejects.toThrow('Загрузка не завершилась за 15 минут')
    await jest.advanceTimersByTimeAsync(900_001)
    await assertion
    expect((jest.mocked(global.fetch).mock.calls[0][1]?.signal as AbortSignal).aborted).toBe(true)
    expect(global.fetch).toHaveBeenCalledTimes(1)
  })
})
