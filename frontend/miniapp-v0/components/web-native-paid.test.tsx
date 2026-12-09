import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { WebPaymentsPanel } from './web-payments-panel'
import { WebGenerationPanel } from './web-generation-panel'

const originalFetch = global.fetch
beforeEach(() => {
  Object.defineProperty(window.crypto, 'randomUUID', {
    configurable: true, value: () => '12345678-1234-1234-1234-123456789abc',
  })
})
afterEach(() => {
  global.fetch = originalFetch
})

test('Lava checkout uses the web session, server package price, and opaque idempotency key', async () => {
  const calls: Array<{ url: string; options: RequestInit | undefined }> = []
  global.fetch = jest.fn().mockImplementation(async (url: string, options?: RequestInit) => {
    calls.push({ url, options })
    if (url.endsWith('/packages')) return {
      ok: true, json: async () => ({ ok: true, available: true, packages: [
        { id: 'p500', name: '500 кредитов', price_rub: '500.00', credits: '550' },
      ] }),
    }
    if (url.endsWith('/create')) return {
      ok: true, json: async () => ({
        ok: true, order_id: 'web_' + 'f'.repeat(32),
        status: 'pending', amount_rub: '500.00', credits: '550',
        payment_url: 'https://gate.lava.top/payment/approved',
      }),
    }
    throw new Error('Unexpected fetch')
  }) as typeof fetch

  render(<WebPaymentsPanel onBalanceChanged={jest.fn()} />)
  await screen.findByRole('option', { name: '500 кредитов · 500.00 ₽ → 550 кредитов' })
  fireEvent.change(screen.getByLabelText('Почта для чека'), {
    target: { value: 'buyer@example.com' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Перейти к пополнению' }))
  const paymentLink = await screen.findByRole('link', { name: 'Открыть страницу оплаты Lava' })
  expect(paymentLink.getAttribute('href')).toBe('https://gate.lava.top/payment/approved')
  expect(paymentLink.getAttribute('rel')).toContain('noopener')
  const paid = calls.find(item => item.url.endsWith('/create'))
  expect(paid?.options).toEqual(expect.objectContaining({
    method: 'POST', credentials: 'same-origin', cache: 'no-store',
  }))
  expect(JSON.parse(String(paid?.options?.body))).toEqual({
    request_key: '12345678123412341234123456789abc',
    package_id: 'p500', email: 'buyer@example.com',
  })
  expect(String(paid?.options?.body)).not.toContain('telegram_id')
})

test('IteroPay sandbox displays SBP and never reloads the live balance after a test credit', async () => {
  const calls: RequestInit[] = []
  const order = {
    ok: true, sandbox: true, order_id: 'web_it_test_' + '1'.repeat(32),
    status: 'pending', credits: '110', amount_rub: '1500.01',
    payment_url: 'https://pay.iteropay.com/pay/pin_test',
  }
  global.fetch = jest.fn().mockImplementation(async (url: string, options: RequestInit) => {
    if (url.endsWith('/iteropay/test/packages')) return {
      ok: true, json: async () => ({ ok: true,
        enabled: true, missing_settings: [],
        packages: [{ id: 'rub', name: 'Пакет СБП', price_rub: '1500.01', credits: '110' }],
      }),
    }
    if (url.endsWith('/iteropay/test/create')) {
      calls.push(options)
      return { ok: true, json: async () => order }
    }
    return { ok: true, json: async () => ({ ...order, status: 'credited', payment_url: null }) }
  }) as typeof fetch

  const refresh = jest.fn()
  render(<WebPaymentsPanel sandbox onBalanceChanged={refresh} />)
  expect(await screen.findByRole('region', { name: 'СБП через IteroPay (TEST)' })).toBeTruthy()
  expect(screen.getByRole('option', { name: /Пакет СБП/ })).toBeTruthy()
  expect(screen.queryByLabelText('Почта для чека')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Создать тестовый счёт' }))
  const link = await screen.findByRole('link', { name: 'Открыть тестовую страницу оплаты СБП' })
  expect(link.getAttribute('href')).toBe(order.payment_url)
  expect(JSON.parse(String(calls[0].body))).toEqual({
    request_key: '12345678123412341234123456789abc', package_id: 'rub',
  })
  fireEvent.click(screen.getByRole('button', { name: 'Проверить оплату' }))
  expect(await screen.findByText('Тестовый кошелёк пополнен на 110 кредитов.')).toBeTruthy()
  expect(refresh).not.toHaveBeenCalled()
})

test('sandbox displays the missing webhook setting without offering checkout', async () => {
  const fetchSettings = jest.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ ok: true,
      enabled: false, missing_settings: ['SIGNING_SECRET'], packages: [],
    }),
  })
  global.fetch = fetchSettings
  render(<WebPaymentsPanel sandbox />)
  expect((await screen.findByRole('status')).textContent).toContain('SIGNING_SECRET')
  expect(screen.queryByRole('button', { name: 'Создать тестовый счёт' })).toBeNull()
  expect(fetchSettings).toHaveBeenCalledTimes(1)
})

test('web generation chooses actual catalog price, sends verified ref ID and polls durable result', async () => {
  const requests: Array<{ url: string; options?: RequestInit }> = []
  global.fetch = jest.fn().mockImplementation(async (url: string, options?: RequestInit) => {
    requests.push({ url, options })
    if (url.endsWith('/models')) return {
      ok: true, json: async () => ({ ok: true, enabled: true, models: [{
        id: 'flux_pro', label: 'GPT Image 2', type: 'image',
        price: '4.0', ratios: ['1:1', '16:9'], max_references: 4,
      }] }),
    }
    if (url.endsWith('/reference')) return {
      ok: true, json: async () => ({ ok: true, reference_id: 'wr_' + 'a'.repeat(32) }),
    }
    if (url.endsWith('/quote')) return {
      ok: true, json: async () => ({
        ok: true, model: 'flux_pro', type: 'image',
        price: '4.0', reference_count: 1, duration: 5, quality: '',
      }),
    }
    if (url.endsWith('/create')) return {
      ok: true, json: async () => ({
        ok: true, task_id: 'web_' + '1'.repeat(32), status: 'pending',
      }),
    }
    if (url.includes('/task/')) return {
      ok: true, json: async () => ({
        ok: true, task: {
          task_id: 'web_' + '1'.repeat(32), type: 'image',
          model: 'flux_pro', status: 'completed',
          result_url: 'https://neuromixbot.com/uploads/web_results/persisted.webp',
          created_at_epoch: 1800000000,
        },
      }),
    }
    throw new Error('Unexpected API call ' + url)
  }) as typeof fetch

  const refresh = jest.fn()
  const refreshTasks = jest.fn()
  render(<WebGenerationPanel onBalanceChanged={refresh} onTaskChanged={refreshTasks} />)
  await screen.findByRole('option', { name: 'GPT Image 2 (фото)' })
  expect(screen.getByRole('button', { name: 'Ожидаем расчёта цены' }).hasAttribute('disabled')).toBe(true)

  const image = new File([new Uint8Array([137, 80, 78, 71])], 'ref.png', { type: 'image/png' })
  fireEvent.change(screen.getByLabelText('Референсы (до 4 изображений)'), {
    target: { files: [image] },
  })
  await screen.findByText('ref.png')
  fireEvent.change(screen.getByLabelText('Описание'), {
    target: { value: 'Portrait with reference image' },
  })
  const createButton = await screen.findByRole('button', { name: 'Создать за 4.0 кредитов' })
  expect(createButton.hasAttribute('disabled')).toBe(false)
  fireEvent.click(createButton)
  expect(await screen.findByText('Задача: генерируется')).toBeTruthy()
  const submission = requests.find(item => item.url.endsWith('/create'))
  expect(JSON.parse(String(submission?.options?.body))).toEqual({
    request_key: '12345678123412341234123456789abc',
    model: 'flux_pro', prompt: 'Portrait with reference image',
    aspect_ratio: '1:1', duration: 5, reference_ids: ['wr_' + 'a'.repeat(32)],
    quality: undefined, expected_price: '4.0',
  })
  fireEvent.click(screen.getByRole('button', { name: 'Проверить статус' }))
  await waitFor(() => {
    expect(screen.getByRole('link', { name: 'Открыть готовый результат' })
      .getAttribute('href')).toContain('/uploads/web_results/persisted.webp')
  })
  expect(refresh).toHaveBeenCalled()
  expect(refreshTasks).toHaveBeenCalled()
})


test.each([
  ['motion_control_v26', 'video', 'video_reference_ids', 'Видео-референс (до 1)', '720p'],
  ['avatar_std', 'audio', 'audio_reference_ids', 'Аудио-референс (до 1)', ''],
] as const)(
  '%s uploads a typed %s reference and submits owner-bound IDs only',
  async (modelId, mediaKind, payloadKey, fileLabel, quality) => {
    const sent: Array<{ path: string; options?: RequestInit }> = []
    global.fetch = jest.fn().mockImplementation(async (path: string, options?: RequestInit) => {
      sent.push({ path, options })
      if (path.endsWith('/models')) return {
        ok: true, json: async () => ({ ok: true, enabled: true, models: [{
          id: modelId, type: 'video', label: modelId,
          price: '15.0', qualities: quality ? ['720p', '1080p'] : [],
          durations: [5], ratios: ['1:1'], max_references: 1,
          max_video_references: mediaKind === 'video' ? 1 : 0,
          max_audio_references: mediaKind === 'audio' ? 1 : 0,
          requires_image: true, requires_audio: mediaKind === 'audio',
        }] }),
      }
      if (path.endsWith('/reference')) {
        const form = options?.body as FormData
        const kind = form.get('video') ? 'video' : form.get('audio') ? 'audio' : 'image'
        const identifier = kind === 'image' ? '1' : '2'
        return { ok: true, json: async () => ({ ok: true, reference_id: 'wr_' + identifier.repeat(32) }) }
      }
      if (path.endsWith('/quote')) return {
        ok: true, json: async () => ({
          ok: true, model: modelId, price: '15.0', type: 'video', duration: 5,
        }),
      }
      if (path.endsWith('/create')) return {
        ok: true, json: async () => ({
          ok: true, task_id: 'web_' + '3'.repeat(32), status: 'pending',
        }),
      }
      throw new Error('Unexpected fetch route ' + path)
    }) as typeof fetch

    render(<WebGenerationPanel onBalanceChanged={jest.fn()} onTaskChanged={jest.fn()} />)
    await screen.findByRole('option', { name: modelId + ' (видео)' })
    const upload = async (label: string, name: string, type: string) => {
      fireEvent.change(screen.getByLabelText(label), {
        target: { files: [new File(['test fixture'], name, { type })] },
      })
      await screen.findByText(name)
    }
    await upload('Референсы (до 1 изображений)', 'person.png', 'image/png')
    await upload(fileLabel, mediaKind === 'video' ? 'motion.mp4' : 'voice.mp3',
      mediaKind === 'video' ? 'video/mp4' : 'audio/mpeg')
    fireEvent.change(screen.getByLabelText('Описание'), {
      target: { value: 'Animate a person convincingly' },
    })
    const button = await screen.findByRole('button', { name: 'Создать за 15.0 кредитов' })
    expect(button.hasAttribute('disabled')).toBe(false)
    fireEvent.click(button)
    expect(await screen.findByText('Задача: генерируется')).toBeTruthy()
    const create = sent.find(item => item.path.endsWith('/create'))
    const request = JSON.parse(String(create?.options?.body))
    expect(request.model).toBe(modelId)
    expect(request.quality).toBe(quality || undefined)
    expect(request.reference_ids).toEqual(['wr_' + '1'.repeat(32)])
    expect(request[payloadKey]).toEqual(['wr_' + '2'.repeat(32)])
    expect(request.expected_price).toBe('15.0')
    expect(request.account_id).toBeUndefined()
    expect(request.telegram_id).toBeUndefined()
  },
)


test('Seedream 5.5 Layers reprices max output count before charging and exposes ZIP', async () => {
  const requests: Array<{ path: string; body: Record<string, unknown> | null }> = []
  global.fetch = jest.fn().mockImplementation(async (path: string, options?: RequestInit) => {
    const body = typeof options?.body === 'string' ? JSON.parse(options.body) : null
    requests.push({ path, body })
    if (path.endsWith('/models')) return {
      ok: true, json: async () => ({ ok: true, enabled: true, models: [{
        id: 'seedream_55_layers', label: 'Seedream 5.5 — слои', type: 'image',
        price: '15.5', qualities: ['1K', '1.5K', '2K', 'auto'],
        ratios: ['1:1'], max_references: 1, requires_reference: true,
        supports_layers: true,
        layers_max_images: { min: 2, max: 100, default: 30 },
        layers_formats: ['png', 'jpeg'],
      }] }),
    }
    if (path.endsWith('/reference')) return {
      ok: true, json: async () => ({ ok: true, reference_id: 'wr_' + 'd'.repeat(32) }),
    }
    if (path.endsWith('/quote')) return {
      ok: true, json: async () => ({
        ok: true, price: body?.max_images === 5 ? '15.5' : '90.5',
      }),
    }
    if (path.endsWith('/create')) return {
      ok: true, json: async () => ({
        ok: true, task_id: 'web_' + 'e'.repeat(32), status: 'pending',
      }),
    }
    if (path.includes('/task/')) return {
      ok: true, json: async () => ({ ok: true, task: {
        task_id: 'web_' + 'e'.repeat(32), type: 'image',
        model: 'seedream_55_layers', status: 'completed',
        result_url: 'https://neuromixbot.com/uploads/web_results/layer-0.png',
        bundle_url: 'https://neuromixbot.com/uploads/web_results/layers.zip',
        output_count: 3, cost: '9.5', created_at_epoch: 1800000000,
      } }),
    }
    throw new Error('Unexpected API route: ' + path)
  }) as typeof fetch

  render(<WebGenerationPanel onBalanceChanged={jest.fn()} onTaskChanged={jest.fn()} />)
  await screen.findByRole('option', { name: 'Seedream 5.5 — слои (фото)' })
  fireEvent.change(screen.getByLabelText('Референсы (до 1 изображений)'), {
    target: { files: [new File(['fake'], 'portrait.png', { type: 'image/png' })] },
  })
  await screen.findByText('portrait.png')
  fireEvent.change(screen.getByLabelText('Описание'), {
    target: { value: 'Extract every independent layer' },
  })
  fireEvent.change(screen.getByLabelText('Максимум изображений (включая основу)'), {
    target: { value: 5 },
  })
  fireEvent.change(screen.getByLabelText('Формат слоёв'), {
    target: { value: 'jpeg' },
  })
  fireEvent.click(screen.getByLabelText('Распознавать текст на слоях'))
  const button = await screen.findByRole('button', { name: 'Создать за 15.5 кредитов' })
  expect(button.hasAttribute('disabled')).toBe(false)
  fireEvent.click(button)
  await screen.findByText('Задача: генерируется')
  const created = requests.find(item => item.path.endsWith('/create'))?.body
  expect(created).toEqual(expect.objectContaining({
    model: 'seedream_55_layers',
    max_images: 5, output_format: 'jpeg', text_recognition: true,
    reference_ids: ['wr_' + 'd'.repeat(32)],
    expected_price: '15.5',
  }))
  expect(requests.some(item =>
    item.path.endsWith('/quote') && item.body?.max_images === 5
      && item.body?.text_recognition === true
  )).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Проверить статус' }))
  expect(await screen.findByRole('link', { name: 'Скачать все слои ZIP' })).toBeTruthy()
  expect(await screen.findByText(/Сохранено слоёв и изображений: 3/)).toBeTruthy()
})


test.each([
  ['file', 'Документ → видео', 'file_reference_ids'],
  ['link', 'Веб-страница → видео', 'link_reference_ids'],
] as const)('Wan3 %s mode owns its input ID and obtains server price before charge',
  async (scenario, label, ownedField) => {
    const calls: Array<{ url: string; body: Record<string, unknown> | null }> = []
    global.fetch = jest.fn().mockImplementation(async (url: string, options?: RequestInit) => {
      const body = typeof options?.body === 'string' ? JSON.parse(options.body) : null
      calls.push({ url, body })
      if (url.endsWith('/models')) return {
        ok: true, json: async () => ({ ok: true, enabled: true, models: [{
          id: 'wan_3', type: 'video', label: 'Wan 3.0',
          price: '15', ratios: ['16:9'], durations: [6], qualities: ['720P'],
          max_references: 10, max_file_references: 1,
          max_link_references: 1, max_audio_references: 5,
          max_video_references: 5,
          enabled: true, supported_modes: ['text', 'file', 'link'],
        }] }),
      }
      if (url.endsWith('/assets')) return {
        ok: true, json: async () => ({ ok: true, assets: [], base_voices: [] }),
      }
      if (url.endsWith('/reference') || url.endsWith('/link')) return {
        ok: true, json: async () => ({ ok: true, reference_id: 'wr_' + 'a'.repeat(32) }),
      }
      if (url.endsWith('/quote')) return {
        ok: true, json: async () => ({ ok: true, price: '15' }),
      }
      if (url.endsWith('/create')) return {
        ok: true, json: async () => ({ ok: true,
          task_id: 'web_' + 'e'.repeat(32), status: 'pending' }),
      }
      throw new Error('Unexpected web route ' + url)
    }) as typeof fetch

    render(<WebGenerationPanel onBalanceChanged={jest.fn()} onTaskChanged={jest.fn()} />)
    await screen.findByRole('option', { name: 'Wan 3.0 (видео)' })
    fireEvent.change(screen.getByLabelText('Сценарий Wan 3.0'), {
      target: { value: scenario },
    })
    expect(await screen.findByRole('option', { name: label })).toBeTruthy()
    if (scenario === 'file') {
      fireEvent.change(screen.getByLabelText(/Документ-референс/), {
        target: { files: [new File(['%PDF-1.7'], 'report.pdf',
          { type: 'application/pdf' })] },
      })
      await screen.findByText('report.pdf')
    } else {
      fireEvent.change(screen.getByLabelText('Ссылка на публичную HTTPS-страницу'), {
        target: { value: 'https://www.example.org/public' },
      })
      fireEvent.click(screen.getByRole('button', {
        name: 'Проверить и привязать страницу',
      }))
      await screen.findByText(/Привязана: https:\/\/www.example.org\/public/)
    }
    fireEvent.change(screen.getByLabelText('Описание'), {
      target: { value: 'Summarize the reference in a cinematic clip' },
    })
    const create = await screen.findByRole('button', { name: 'Создать за 15 кредитов' })
    fireEvent.click(create)
    expect(await screen.findByText('Задача: генерируется')).toBeTruthy()
    const quote = calls.find(x => x.url.endsWith('/quote'))?.body
    const posted = calls.find(x => x.url.endsWith('/create'))?.body
    expect(quote?.[ownedField]).toEqual(['wr_' + 'a'.repeat(32)])
    expect(posted?.[ownedField]).toEqual(['wr_' + 'a'.repeat(32)])
    expect(posted?.wan_scenario).toBe(scenario)
    expect(posted?.expected_price).toBe('15')
    expect(posted?.telegram_id).toBeUndefined()
    expect(posted?.reference_link_urls).toBeUndefined()
    expect(posted?.reference_file_urls).toBeUndefined()
  },
)


test('Seedream 5.5 browser sends output format, transparent background and NSFW setting with quote', async () => {
  const calls: Array<{ path: string; body: Record<string, unknown> | null }> = []
  global.fetch = jest.fn().mockImplementation(async (path: string, options?: RequestInit) => {
    const body = typeof options?.body === 'string' ? JSON.parse(options.body) : null
    calls.push({ path, body })
    if (path.endsWith('/models')) return {
      ok: true, json: async () => ({ ok: true, enabled: true, models: [{
        id: 'seedream_55', label: 'Seedream 5.5', type: 'image',
        price: '3', ratios: ['1:1', '16:9'], qualities: ['1K', '1.5K', '2K'],
        max_references: 10, supports_output_format: true,
        supports_background: true, supports_nsfw_checker: true,
      }] }),
    }
    if (path.endsWith('/quote')) return {
      ok: true, json: async () => ({ ok: true, price: '3' }),
    }
    if (path.endsWith('/create')) return {
      ok: true, json: async () => ({ ok: true, task_id: 'web_' + 'd'.repeat(32),
        status: 'pending' }),
    }
    throw new Error('Unexpected ' + path)
  }) as typeof fetch
  render(<WebGenerationPanel onBalanceChanged={jest.fn()} onTaskChanged={jest.fn()} />)
  await screen.findByRole('option', { name: 'Seedream 5.5 (фото)' })
  fireEvent.change(screen.getByLabelText('Описание'), {
    target: { value: 'A fox against a transparent background' },
  })
  fireEvent.change(screen.getByLabelText('Формат результата Seedream'), {
    target: { value: 'png' },
  })
  fireEvent.change(screen.getByLabelText('Фон Seedream'), {
    target: { value: 'transparent' },
  })
  fireEvent.click(screen.getByLabelText('Проверять NSFW'))
  fireEvent.click(await screen.findByRole('button', { name: 'Создать за 3 кредитов' }))
  expect(await screen.findByText('Задача: генерируется')).toBeTruthy()
  for (const endpoint of ['/quote', '/create']) {
    const payload = calls.filter(c => c.path.endsWith(endpoint)).at(-1)?.body
    expect(payload).toEqual(expect.objectContaining({
      model: 'seedream_55',
      output_format: 'png', background: 'transparent',
      nsfw_checker: true,
    }))
  }
})
