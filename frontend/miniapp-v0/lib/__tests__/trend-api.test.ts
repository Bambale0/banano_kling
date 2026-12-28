import fs from 'node:fs'
import path from 'node:path'

import { runPinterestRepeatTrend, runTrend, TrendRunRequestError } from '../trend-api'

describe('runPinterestRepeatTrend', () => {
  it('sends a fresh client request id for structured Pinterest launch correlation', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      text: async () => JSON.stringify({
        ok: true,
        status: 'queued',
        task_id: 'pinterest-repeat-task',
        task_type: 'image',
        credits: 10,
        cost: 5,
        model: 'banana_pro',
        model_label: 'Nano Banana Pro',
        aspect_ratio: '1:1',
        duration: null,
        prompt_hidden: true,
        prompt_actions_allowed: false,
        trend_id: 42,
      }),
    })
    global.fetch = fetchMock as unknown as typeof fetch

    await runPinterestRepeatTrend(
      42,
      ['https://example.test/reference.jpg', 'https://example.test/person.jpg'],
      { heightCm: 165, weightKg: 55, model: 'banana_pro' },
    )

    const [, options] = fetchMock.mock.calls[0] as [string, RequestInit]
    const body = JSON.parse(String(options.body))
    expect(body.trend_id).toBe(42)
    expect(body.client_request_id).toEqual(expect.any(String))
    expect(body.client_request_id.length).toBeGreaterThanOrEqual(8)
    expect(body.height_cm).toBe(165)
    expect(body.weight_kg).toBe(55)
    expect(body.model).toBe('banana_pro')
  })
})

describe('runTrend', () => {
  it('sends typed image and video slots without changing their positions', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      text: async () => JSON.stringify({
        ok: true,
        status: 'queued',
        task_id: 'typed-task',
        task_type: 'video',
        credits: 10,
        cost: 5,
        model: 'seedance_2_5',
        model_label: 'Seedance 2.5',
        aspect_ratio: 'adaptive',
        duration: 5,
        prompt_hidden: true,
        prompt_actions_allowed: false,
        trend_id: 42,
      }),
    })
    global.fetch = fetchMock

    await runTrend(
      42,
      ['https://example.test/face.jpg', 'https://example.test/motion.mp4'],
      {},
      'trend-request-typed',
      [
        { media_type: 'image', position: 1, url: 'https://example.test/face.jpg' },
        { media_type: 'video', position: 1, url: 'https://example.test/motion.mp4' },
      ],
    )

    const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))
    expect(body.reference_inputs).toEqual([
      { media_type: 'image', position: 1, url: 'https://example.test/face.jpg' },
      { media_type: 'video', position: 1, url: 'https://example.test/motion.mp4' },
    ])
  })

  beforeEach(() => {
    window.sessionStorage.clear()
    window.history.replaceState({}, '', '/mini-app/')
    const webApp = window.Telegram?.WebApp
    if (!webApp) throw new Error('Telegram WebApp mock is unavailable')
    webApp.initData = 'signed-init-data'
    webApp.initDataUnsafe = { start_param: '' }
  })

  afterEach(() => {
    jest.restoreAllMocks()
    const webApp = window.Telegram?.WebApp
    if (webApp) {
      webApp.initData = 'mock_init_data'
      webApp.initDataUnsafe = { start_param: '' }
    }
  })

  it('sends only the trend id and uploaded references, never generation settings', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      text: async () =>
        JSON.stringify({
          ok: true,
          status: 'queued',
          task_id: 'trend-task-1',
          task_type: 'image',
          saved_url: null,
          credits: 4,
          cost: 1,
          model: 'banana_pro',
          model_label: 'Nano Banana Pro',
          aspect_ratio: '1:1',
          duration: null,
          prompt_hidden: true,
          prompt_actions_allowed: false,
          trend_id: 42,
        }),
    })
    global.fetch = fetchMock as unknown as typeof fetch

    const result = await runTrend(
      42,
      ['https://example.test/reference.jpg'],
      {},
      'trend-request-123',
    )

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, options] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/mini-app/api/trends/run')
    expect(options.method).toBe('POST')

    const body = JSON.parse(String(options.body))
    expect(body).toEqual({
      init_data: 'signed-init-data',
      trend_id: 42,
      reference_urls: ['https://example.test/reference.jpg'],
      client_request_id: 'trend-request-123',
    })
    expect(body).not.toHaveProperty('model')
    expect(body).not.toHaveProperty('prompt')
    expect(body).not.toHaveProperty('ratio')
    expect(body).not.toHaveProperty('quality')
    expect(body).not.toHaveProperty('duration')
    expect(body).not.toHaveProperty('generation_settings')

    expect(result.task.model).toBe('banana_pro')
    expect(result.task.aspect_ratio).toBe('1:1')
    expect(result.task.prompt_hidden).toBe(true)
    expect(result.task.prompt_actions_allowed).toBe(false)
  })

  it('sends only declared user values alongside the trend id and references', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      text: async () =>
        JSON.stringify({
          ok: true,
          status: 'queued',
          task_id: 'trend-task-variable',
          task_type: 'video',
          saved_url: null,
          credits: 4,
          cost: 1,
          model: 'seedance_2',
          model_label: 'Seedance 2.0',
          aspect_ratio: '9:16',
          duration: 5,
          prompt_hidden: true,
          prompt_actions_allowed: false,
          trend_id: 42,
        }),
    })
    global.fetch = fetchMock as unknown as typeof fetch

    await runTrend(
      42,
      ['https://example.test/reference.jpg'],
      { Возраст: '28' },
      'trend-request-456',
    )

    const [, options] = fetchMock.mock.calls[0] as [string, RequestInit]
    const body = JSON.parse(String(options.body))
    expect(body).toEqual({
      init_data: 'signed-init-data',
      trend_id: 42,
      reference_urls: ['https://example.test/reference.jpg'],
      client_request_id: 'trend-request-456',
      user_values: { Возраст: '28' },
    })
    expect(body).not.toHaveProperty('prompt')
    expect(body).not.toHaveProperty('generation_settings')
  })

  it('allows a new request id after an explicit terminal failure', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 500,
      text: async () => JSON.stringify({
        ok: false,
        error: 'Provider rejected the request and credits were returned',
        retry_same_request: false,
      }),
    }) as unknown as typeof fetch

    await expect(
      runTrend(42, ['https://example.test/reference.jpg'], {}, 'trend-request-terminal'),
    ).rejects.toMatchObject<Partial<TrendRunRequestError>>({
      message: 'Provider rejected the request and credits were returned',
      retrySameRequest: false,
    })
  })

  it('keeps the same request id for an uncertain in-flight failure', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 500,
      text: async () => JSON.stringify({
        ok: false,
        error: 'Не удалось запустить тренд. Попробуйте ещё раз.',
        retry_same_request: true,
      }),
    }) as unknown as typeof fetch

    await expect(
      runTrend(42, ['https://example.test/reference.jpg'], {}, 'trend-request-uncertain'),
    ).rejects.toMatchObject<Partial<TrendRunRequestError>>({
      retrySameRequest: true,
    })
  })

  it('keeps all generation controls out of the user trend runner', () => {
    const runnerPath = path.join(
      process.cwd(),
      'components',
      'trend-runner-dialog.tsx',
    )
    const source = fs.readFileSync(runnerPath, 'utf8')

    expect(source).toContain('runTrend(')
    expect(source).toContain('multiple')
    expect(source).not.toContain('resolveTrendSettings')
    expect(source).not.toContain('generateImage')
    expect(source).not.toContain('generateVideo')
    expect(source).not.toContain('<ModelSelect')
    expect(source).not.toContain('<RatioSelect')
    expect(source).not.toContain('<QualitySelect')
  })
})


describe('trend video quote confirmation', () => {
  it('quotes typed references without reserving an id or starting generation', async () => {
    const { quoteTrendVideo } = await import('../trend-api')
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      text: async () => JSON.stringify({
        ok: true, quote_only: true, cost: 15, quote_hash: 'measured-quote',
        source_video_seconds: 10, output_seconds: 5, billable_seconds: 15,
        admin_free: false,
      }),
    })
    global.fetch = fetchMock as unknown as typeof fetch
    const result = await quoteTrendVideo(
      71, ['https://example.test/face.jpg', 'https://example.test/clip.mp4'], {},
      [
        { media_type: 'image', position: 1, url: 'https://example.test/face.jpg' },
        { media_type: 'video', position: 1, url: 'https://example.test/clip.mp4' },
      ],
    )
    expect(result.cost).toBe(15)
    const payload = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))
    expect(payload.pricing_quote_only).toBe(true)
    expect(payload).not.toHaveProperty('client_request_id')
    expect(payload).not.toHaveProperty('pricing_quote_hash')
    expect(payload.reference_inputs).toHaveLength(2)
  })

  it('sends only an approved hash on an idempotent paid launch', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      text: async () => JSON.stringify({
        ok: true, status: 'queued', task_id: 'confirmed-trend',
        task_type: 'video', credits: 9, cost: 15,
        model: 'seedance_2', model_label: 'Seedance 2',
        aspect_ratio: '9:16', duration: 5, prompt_hidden: true,
        prompt_actions_allowed: false, trend_id: 71,
      }),
    })
    global.fetch = fetchMock as unknown as typeof fetch
    await runTrend(71, ['https://example.test/me.jpg'], {}, 'stable-request-id', [], 'approved-quote', 3)
    const payload = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))
    expect(payload.pricing_quote_hash).toBe('approved-quote')
    expect(payload.trend_model_version).toBe(3)
    expect(payload.client_request_id).toBe('stable-request-id')
    expect(payload).not.toHaveProperty('cost')
  })
})
