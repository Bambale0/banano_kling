export {}

jest.mock('../api', () => ({
  getApiBasePath: () => '/mini-app/api', getInitData: () => mockInitData, getStartParamFallback: () => '',
}))

let mockInitData = 'signed-init-data'
const fetchMock = jest.fn()
const response = (payload: unknown, status = 200) => ({ ok: status < 400, status, text: async () => JSON.stringify(payload) }) as Response
let api: typeof import('../wan3-prime-api')
const originalReader = global.FileReader
function success(url: string, options: RequestInit) {
  if (url.endsWith('/init')) return response({ ok: true, upload_id: JSON.parse(String(options.body)).upload_id, chunk_size: 5 })
  if (url.endsWith('/complete')) return response({ ok: true, url: 'https://owned.test/photo.jpeg', kind: 'image', filename: 'photo.jpeg', size: 10 })
  if (url.endsWith('/cancel')) return response({ ok: true, status: 'cancelled' })
  return response({ ok: true })
}
beforeEach(() => {
  mockInitData = 'signed-init-data'; sessionStorage.clear()
  jest.resetModules(); fetchMock.mockReset(); global.fetch = fetchMock
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Desktop Chrome')
  api = jest.requireActual('../wan3-prime-api')
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => success(url, options))
})
afterEach(() => { jest.restoreAllMocks(); global.FileReader = originalReader })

test.each(['iPhone iOS 18_7', 'iPad', 'iPod', 'Android Chrome', 'Telegram-Android'])('uses bounded JSON chunks on %s', async userAgent => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue(userAgent)
  const progress = jest.fn()
  await api.uploadWan3PrimeReference('image', new File(['0123456789'], 'Фото.jpeg', { type: 'image/jpeg' }), undefined, progress)
  const chunks = fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk'))
  expect(chunks).toHaveLength(2)
  chunks.forEach(([, options], index) => {
    expect(options.headers['Content-Type']).toBe('application/json')
    expect(options.headers['X-Telegram-Init-Data']).toBe('signed-init-data')
    const body = JSON.parse(options.body)
    expect(body).toMatchObject({ index, total: 2, init_data: 'signed-init-data', start_param_fallback: '' })
    expect(atob(body.chunk_base64)).toBe(index === 0 ? '01234' : '56789')
    expect(body.upload_id).toBe(JSON.parse(fetchMock.mock.calls[0][1].body).upload_id)
  })
  expect(progress.mock.calls).toEqual([[0, 10], [5, 10], [10, 10]])
})

test('desktop multipart rejection retries the same chunk once as JSON', async () => {
  let rejected = false
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/chunk') && options.body instanceof FormData && !rejected) {
      rejected = true
      return response({ ok: false, code: 'invalid_upload_multipart', error: 'Не удалось прочитать загрузку.' }, 400)
    }
    return success(url, options)
  })
  await api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg', { type: 'image/jpeg' }))
  const chunks = fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk'))
  expect(chunks).toHaveLength(2)
  expect(chunks[0][1].body).toBeInstanceOf(FormData)
  const body = JSON.parse(chunks[1][1].body)
  expect(body.upload_id).toBe(chunks[0][1].body.get('upload_id'))
  expect(body.index).toBe(0); expect(atob(body.chunk_base64)).toBe('01234')
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/init'))).toHaveLength(1)
})

test('desktop-mode iPad uses JSON chunks too', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Macintosh Safari')
  jest.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
  Object.defineProperty(navigator, 'maxTouchPoints', { configurable: true, value: 5 })
  try {
    await api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg'))
    expect(fetchMock.mock.calls[1][1].headers['Content-Type']).toBe('application/json')
  } finally { delete (navigator as any).maxTouchPoints }
})

test('JSON fallback failure cancels once without creating another upload session', async () => {
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/chunk')) return options.body instanceof FormData
      ? response({ ok: false, code: 'invalid_upload_multipart', error: 'multipart rejected' }, 400)
      : response({ ok: false, code: 'validation_error', error: 'Upload session not found' }, 404)
    return success(url, options)
  })
  await expect(api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg'))).rejects.toThrow('Upload session not found')
  expect(fetchMock.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['init', 'chunk', 'chunk', 'cancel'])
})

test('an authorization rejection does not try another transport', async () => {
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => url.endsWith('/chunk')
    ? response({ ok: false, code: 'auth_invalid', error: 'expired auth' }, 401) : success(url, options))
  await expect(api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg'))).rejects.toThrow('expired auth')
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk'))).toHaveLength(1)
  expect(fetchMock.mock.calls.at(-1)[0]).toMatch(/\/cancel$/)
})

test('cancelling during JSON file reading aborts the reader and releases the same reservation', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('iPhone')
  let reader: FileReader | undefined
  global.FileReader = class {
    onload: (() => void) | null = null; onerror: (() => void) | null = null; onabort: (() => void) | null = null
    result: ArrayBuffer | null = null
    readAsArrayBuffer = () => { this.result = new Uint8Array(5).buffer; this.onload?.() }
    abort = jest.fn(() => { this.onabort?.() })
    readAsDataURL = jest.fn(() => { reader = this as unknown as FileReader })
  } as unknown as typeof FileReader
  const controller = new AbortController()
  const result = api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg'), controller.signal)
  const rejected = expect(result).rejects.toMatchObject({ name: 'AbortError' })
  for (let turn = 0; turn < 100 && !reader; turn += 1) await Promise.resolve()
  expect(reader).toBeDefined()
  controller.abort(); await rejected
  expect(reader!.abort).toHaveBeenCalledTimes(1)
  expect(fetchMock.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['init', 'cancel'])
})

test('a stalled JSON read times out and releases its reservation', async () => {
  jest.useFakeTimers()
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Android')
  const abort = jest.fn()
  global.FileReader = class {
    result: ArrayBuffer | null = null; onload: (() => void) | null = null
    readAsArrayBuffer = () => { this.result = new Uint8Array(5).buffer; this.onload?.() }
    readAsDataURL = jest.fn(); abort = abort
  } as unknown as typeof FileReader
  try {
    const result = api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg'))
    const rejected = expect(result).rejects.toThrow('Сервер не ответил за 15 минут')
    await jest.advanceTimersByTimeAsync(api.WAN3_PRIME_MEDIA_TIMEOUT_MS)
    await rejected
    expect(abort).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['init', 'cancel'])
    expect(jest.getTimerCount()).toBe(0)
  } finally { jest.useRealTimers() }
})


test.each(['Desktop Chrome', 'iPhone'])('retries a disconnected chunk once with the same upload and bytes on %s', async userAgent => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue(userAgent)
  let interrupted = false
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/chunk') && !interrupted) {
      interrupted = true
      return response({ ok: false, code: 'upload_interrupted', error: 'Connection lost' }, 499)
    }
    return success(url, options)
  })
  await api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg'))
  const chunks = fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk'))
  expect(chunks).toHaveLength(2)
  const firstId = chunks[0][1].body instanceof FormData ? chunks[0][1].body.get('upload_id') : JSON.parse(chunks[0][1].body).upload_id
  const retried = JSON.parse(chunks[1][1].body)
  expect(retried.upload_id).toBe(firstId)
  expect(retried.index).toBe(0)
  expect(atob(retried.chunk_base64)).toBe('01234')
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/init'))).toHaveLength(1)
})

test('persistent disconnection stops after two chunk attempts and cancels the reservation', async () => {
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => url.endsWith('/chunk')
    ? response({ ok: false, code: 'upload_interrupted', error: 'Connection lost' }, 499) : success(url, options))
  await expect(api.uploadWan3PrimeReference('image', new File(['01234'], 'photo.jpeg'))).rejects.toThrow('Connection lost')
  expect(fetchMock.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['init', 'chunk', 'chunk', 'cancel'])
})

// Models an Android picker/content-provider handle that cannot be re-opened
// after the event turn has yielded to remote initialization.
test('snapshots the picked image before awaiting a remote upload session', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Telegram-Android Samsung')
  const picked = new File(['0123456789'], 'picked.jpeg', { type: 'image/jpeg' })
  const slice = picked.slice.bind(picked)
  let networkStarted = false
  jest.spyOn(picked, 'slice').mockImplementation((...args) => {
    if (networkStarted) throw new DOMException('Native picker handle expired', 'NotReadableError')
    return slice(...args)
  })
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    networkStarted = true
    return success(url, options)
  })
  await expect(api.uploadWan3PrimeReference('image', picked)).resolves.toMatchObject({ url: 'https://owned.test/photo.jpeg' })
  const chunks = fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk'))
  expect(chunks).toHaveLength(2)
  expect(chunks.map(([, opts]) => atob(JSON.parse(opts.body).chunk_base64)).join('')).toBe('0123456789')
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/cancel'))).toHaveLength(0)
})

test('Telegram WebView recovers image bytes through Blob.arrayBuffer when FileReader fails', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Telegram-Android')
  const picked = new File(['0123456789'], 'picked.png', { type: 'image/png' })
  const arrayBuffer = jest.fn().mockResolvedValue(new Uint8Array([48, 49, 50, 51, 52, 53, 54, 55, 56, 57]).buffer)
  Object.defineProperty(picked, 'arrayBuffer', { value: arrayBuffer })
  jest.spyOn(FileReader.prototype, 'readAsArrayBuffer').mockImplementation(function (this: FileReader) {
    this.onerror?.(new ProgressEvent('error') as ProgressEvent<FileReader>)
  })
  await expect(api.uploadWan3PrimeReference('image', picked)).resolves.toMatchObject({ url: 'https://owned.test/photo.jpeg' })
  expect(arrayBuffer).toHaveBeenCalledTimes(1)
  const chunks = fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk'))
  expect(chunks).toHaveLength(2)
  expect(chunks.map(([, options]) => atob(JSON.parse(options.body).chunk_base64)).join('')).toBe('0123456789')
})

test('unreadable picked photo fails before reserving server quota', async () => {
  global.FileReader = class {
    onerror: (() => void) | null = null
    readAsArrayBuffer() { this.onerror?.() }
  } as unknown as typeof FileReader
  const unreadable = new File(['photo'], 'photo.jpeg')
  Object.defineProperty(unreadable, 'arrayBuffer', { value: jest.fn().mockRejectedValue(new Error('Native picker handle expired')) })
  await expect(api.uploadWan3PrimeReference('image', unreadable)).rejects.toBeInstanceOf(api.Wan3ImageReadError)
  expect(fetchMock).not.toHaveBeenCalled()
  expect(api.wan3SafeError(new api.Wan3ImageReadError(), 'fallback')).toContain('Выберите его заново')
})

test('synchronous Blob fallback failure does not reserve upload quota', async () => {
  const unreadable = new File(['photo'], 'photo.jpeg', { type: 'image/jpeg' })
  Object.defineProperty(unreadable, 'arrayBuffer', { value: () => { throw new Error('Expired native file') } })
  jest.spyOn(FileReader.prototype, 'readAsArrayBuffer').mockImplementation(function (this: FileReader) {
    this.onerror?.(new ProgressEvent('error') as ProgressEvent<FileReader>)
  })
  await expect(api.uploadWan3PrimeReference('image', unreadable)).rejects.toBeInstanceOf(api.Wan3ImageReadError)
  expect(fetchMock).not.toHaveBeenCalled()
})

test('cancelling the initial picked-photo read creates no server reservation', async () => {
  let reader: FileReader | undefined
  global.FileReader = class {
    readAsArrayBuffer() { reader = this as unknown as FileReader }
    abort = jest.fn()
  } as unknown as typeof FileReader
  const controller = new AbortController()
  const result = api.uploadWan3PrimeReference('image', new File(['photo'], 'photo.jpeg'), controller.signal)
  const rejected = expect(result).rejects.toMatchObject({ name: 'AbortError' })
  expect(reader).toBeDefined()
  controller.abort(); await rejected
  expect(reader!.abort).toHaveBeenCalledTimes(1)
  expect(fetchMock).not.toHaveBeenCalled()
})

test('HTML 524 retries the same chunk without repeating the preceding chunk', async () => {
  let timedOut = false
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/chunk') && options.body instanceof FormData &&
        options.body.get('index') === '1' && !timedOut) {
      timedOut = true
      return { ok: false, status: 524, text: async () => '<html>Timeout</html>' }
    }
    return success(url, options)
  })
  await api.uploadWan3PrimeReference('image', new File(['0123456789'], 'photo.jpeg', { type: 'image/jpeg' }))
  const chunks = fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk'))
  expect(chunks).toHaveLength(3)
  expect(chunks[0][1].body.get('index')).toBe('0')
  expect(chunks[1][1].body.get('index')).toBe('1')
  expect(JSON.parse(chunks[2][1].body)).toMatchObject({
    upload_id: chunks[1][1].body.get('upload_id'),
    index: 1,
  })
})

test('HappyWan continues after repeated 524 from the first unacknowledged chunk, without reserving again', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Telegram-Android')
  const file = new File(['0123456789ABCDE'], 'reference.mp4', { type: 'video/mp4' })
  const records = new Map<number, string>()
  let outages = 2
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/chunk')) {
      const body = JSON.parse(String(options.body))
      const bytes = atob(body.chunk_base64)
      const previous = records.get(body.index)
      if (previous !== undefined) expect(previous).toBe(bytes)
      records.set(body.index, bytes)
      if (body.index === 1 && outages-- > 0) {
        return { ok: false, status: 524, text: async () => '<html>Timeout</html>' } as Response
      }
    }
    return success(url, options)
  })
  const initialProgress = jest.fn()
  await expect(api.uploadWan3PrimeReference('video', file, undefined, initialProgress, { resumeOnTimeout: true }))
    .rejects.toMatchObject({ name: 'Wan3UploadCanResume' })
  expect(initialProgress.mock.calls).toEqual([[0, 15], [5, 15]])
  expect(fetchMock.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['init', 'chunk', 'chunk', 'chunk'])
  const resumedProgress = jest.fn()
  await expect(api.uploadWan3PrimeReference('video', file, undefined, resumedProgress, { resumeOnTimeout: true }))
    .resolves.toMatchObject({ url: 'https://owned.test/photo.jpeg' })
  const chunks = fetchMock.mock.calls.filter(([url]) => url.endsWith('/chunk')).map(([, opts]) => JSON.parse(opts.body))
  expect(chunks.map(part => part.index)).toEqual([0, 1, 1, 1, 2])
  expect(new Set(chunks.map(part => part.upload_id)).size).toBe(1)
  expect(resumedProgress.mock.calls).toEqual([[5, 15], [10, 15], [15, 15]])
  expect(Array.from(records.values()).join('')).toBe('0123456789ABCDE')
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/cancel'))).toHaveLength(0)
})

test('HappyWan never resumes a different File even when name and size match', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('iPhone')
  const selected = new File(['0123456789'], 'reference.mp4')
  const changed = new File(['abcdefghij'], 'reference.mp4')
  let fail = true
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (fail && url.endsWith('/chunk') && JSON.parse(String(options.body)).index === 1) {
      return response({ ok: false, code: 'timeout', error: 'slow' }, 504)
    }
    return success(url, options)
  })
  await expect(api.uploadWan3PrimeReference('video', selected, undefined, undefined, { resumeOnTimeout: true }))
    .rejects.toMatchObject({ name: 'Wan3UploadCanResume' })
  fail = false
  await api.uploadWan3PrimeReference('video', changed, undefined, undefined, { resumeOnTimeout: true })
  const requests = fetchMock.mock.calls.filter(([url]) => url.endsWith('/init') || url.endsWith('/cancel'))
  expect(requests.map(([url]) => url.split('/').at(-1))).toEqual(['init', 'cancel', 'init'])
  expect(JSON.parse(requests[0][1].body).upload_id).toBe(JSON.parse(requests[1][1].body).upload_id)
  expect(JSON.parse(requests[2][1].body).upload_id).not.toBe(JSON.parse(requests[0][1].body).upload_id)
})

test('discard after a resumable error releases only the exact pending reference', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Android')
  const file = new File(['0123456789'], 'reference.mp4')
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => url.endsWith('/chunk')
    ? response({ ok: false, code: 'timeout', error: 'slow' }, 504) : success(url, options))
  await expect(api.uploadWan3PrimeReference('video', file, undefined, undefined, { resumeOnTimeout: true }))
    .rejects.toMatchObject({ name: 'Wan3UploadCanResume' })
  const id = JSON.parse(String(fetchMock.mock.calls[0][1].body)).upload_id
  await api.discardResumableWanReference(new File(['0123456789'], 'reference.mp4'))
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/cancel'))).toBe(false)
  await api.discardResumableWanReference(file)
  const cancellations = fetchMock.mock.calls.filter(([url]) => url.endsWith('/cancel'))
  expect(cancellations).toHaveLength(1)
  expect(JSON.parse(String(cancellations[0][1].body)).upload_id).toBe(id)
})

test('HappyWan recovers a lost finalization response without resending the complete file', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Android')
  const file = new File(['0123456789'], 'reference.mp4')
  let completion = 0
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/complete') && completion++ === 0) {
      return { ok: false, status: 524, text: async () => '<html>Timeout</html>' } as Response
    }
    return success(url, options)
  })
  const upload = () => api.uploadWan3PrimeReference('video', file, undefined, undefined, { resumeOnTimeout: true })
  await expect(upload()).rejects.toMatchObject({ name: 'Wan3UploadCanResume' })
  await expect(upload()).resolves.toMatchObject({ url: 'https://owned.test/photo.jpeg' })
  expect(fetchMock.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['init', 'chunk', 'chunk', 'complete', 'complete'])
  expect(fetchMock.mock.calls[3][1].body).toBe(fetchMock.mock.calls[4][1].body)
})

test('browser switching owners cannot resume or discard the first signed owner reservation', async () => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Android')
  const ownerA = 'user=%7B%22id%22%3A1%7D&hash=one'
  const ownerB = 'user=%7B%22id%22%3A2%7D&hash=two'
  const file = new File(['0123456789'], 'reference.mp4')
  mockInitData = ownerA
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/chunk') && mockInitData === ownerA) {
      return response({ ok: false, code: 'timeout', error: 'slow' }, 524)
    }
    return success(url, options)
  })
  const upload = () => api.uploadWan3PrimeReference('video', file, undefined, undefined, { resumeOnTimeout: true })
  await expect(upload()).rejects.toMatchObject({ name: 'Wan3UploadCanResume' })
  const reservationA = JSON.parse(String(fetchMock.mock.calls[0][1].body)).upload_id
  mockInitData = ownerB
  fetchMock.mockClear()
  await api.discardResumableWanReference(file)
  expect(fetchMock).not.toHaveBeenCalled()
  await upload()
  const ownerBRequests = fetchMock.mock.calls.map(([, opts]) => JSON.parse(opts.body))
  expect(ownerBRequests.every(body => body.upload_id !== reservationA)).toBe(true)
  expect(sessionStorage.getItem('__wan3_pending_upload_1')).toContain(reservationA)
  mockInitData = ownerA
  fetchMock.mockClear()
  await api.discardResumableWanReference(file)
  expect(fetchMock.mock.calls).toHaveLength(1)
  expect(fetchMock.mock.calls[0][0]).toMatch(/\/cancel$/)
  expect(JSON.parse(fetchMock.mock.calls[0][1].body).upload_id).toBe(reservationA)
})

test.each(['resume', 'abort'])('HappyWan preserves a chunk while Android is offline: %s', async action => {
  jest.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Telegram-Android')
  const online = jest.spyOn(navigator, 'onLine', 'get').mockReturnValue(true)
  const controller = new AbortController()
  let disconnected!: () => void
  const offline = new Promise<void>(resolve => { disconnected = resolve })
  const indices: number[] = []
  fetchMock.mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/chunk')) {
      const body = JSON.parse(String(options.body))
      indices.push(body.index)
      if (indices.length === 2) {
        online.mockReturnValue(false)
        disconnected()
        throw new TypeError('Network unavailable')
      }
    }
    return success(url, options)
  })
  const file = new File(['0123456789ABCDE'], 'clip.mp4', { type: 'video/mp4' })
  const result = api.uploadWan3PrimeReference('video', file, controller.signal, undefined, { resumeOnTimeout: true })
  await offline
  await new Promise(resolve => setTimeout(resolve, 25))
  expect(indices).toEqual([0, 1])
  if (action === 'abort') controller.abort()
  online.mockReturnValue(true)
  window.dispatchEvent(new Event('online'))
  if (action === 'abort') {
    await expect(result).rejects.toMatchObject({ name: 'AbortError' })
    expect(indices).toEqual([0, 1])
  } else {
    await expect(result).resolves.toMatchObject({ url: 'https://owned.test/photo.jpeg' })
    expect(indices).toEqual([0, 1, 1, 2])
  }
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/init'))).toHaveLength(1)
})
