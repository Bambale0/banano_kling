import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { HappyWanForm, initialHappyWanRecipe } from '@/components/forms/happywan-form'
import * as api from '@/lib/wan3-prime-api'

jest.mock('@/lib/wan3-prime-api', () => ({
  ...jest.requireActual('@/lib/wan3-prime-api'),
  fetchWan3PrimeTrendPlan: jest.fn(), fetchWan3PrimeRepeatPlan: jest.fn(),
  uploadWan3PrimeReference: jest.fn(), quoteHappyWan: jest.fn(), generateHappyWan: jest.fn(),
}))
const mock = api as jest.Mocked<typeof api>
beforeEach(() => jest.clearAllMocks())

test.each(['happywan', 'happywan_prime'] as const)('opening a published %s restores settings and submits only after both clicks', async model => {
  const saved = { ...initialHappyWanRecipe(model), duration: 12, resolution: '1080P' as const, aspect_ratio: '21:9' as const, audio: false }
  mock.fetchWan3PrimeTrendPlan.mockResolvedValue({
    ok: true, trend_id: 42, repeat_plan_hash: 'recipe-v1', recipe: saved,
    slots: [
      { key: 'image:0', kind: 'image', role: 'reference', index: 0, binding: 'fixed' },
      { key: 'video:0', kind: 'video', role: 'reference', index: 0, binding: 'upload' },
    ],
  })
  mock.uploadWan3PrimeReference.mockResolvedValue({ ok: true, url: 'https://owned/viewer.mp4', size: 12, filename: 'viewer.mp4', kind: 'video' })
  mock.quoteHappyWan.mockResolvedValue({ ok: true, quote_hash: 'quote-v1', reserve_cost: 3, admin_free: false,
    auto_duration: false, tariff_missing: false, billing_duration_seconds: 12, source_video_duration_seconds: 0 })
  mock.generateHappyWan.mockResolvedValue({ ok: true, status: 'queued', model, internal_task_id: 'one', reserve_cost: 3 })
  render(<HappyWanForm trendId={42} credits={20} />)
  expect(await screen.findByRole('heading', { name: model === 'happywan' ? 'HappyWan' : 'HappyWan Prime' })).toBeVisible()
  expect(screen.getByLabelText('Длительность HappyWan')).toHaveValue('12')
  expect(screen.getByLabelText('Формат кадра')).toHaveValue('21:9')
  expect(screen.getByLabelText('Генерировать звук')).not.toBeChecked()
  expect(screen.getByText('Фото 1: материал автора')).toBeVisible()
  const check = screen.getByRole('button', { name: 'Проверить настройки' })
  expect(check).toBeDisabled()
  expect(mock.quoteHappyWan).not.toHaveBeenCalled()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('Загрузить: Видео 1'), { target: {
    files: [new File(['fixture'], 'viewer.mp4', { type: 'video/mp4' })],
  }})
  await waitFor(() => expect(check).toBeEnabled())
  fireEvent.click(check)
  const create = await screen.findByRole('button', { name: 'Создать видео' })
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  fireEvent.click(create)
  await waitFor(() => expect(mock.generateHappyWan).toHaveBeenCalledTimes(1))
  expect(mock.generateHappyWan.mock.calls[0][0].recipe).toMatchObject({
    model, trend_id: 42, repeat_plan_hash: 'recipe-v1', prompt: '', duration: 12,
    aspect_ratio: '21:9', reference_image_urls: [], reference_video_urls: [],
    repeat_replacements: { 'video:0': 'https://owned/viewer.mp4' },
  })
})

test('incomplete older feed recipes fail closed instead of opening a new job', async () => {
  mock.fetchWan3PrimeRepeatPlan.mockRejectedValue(new api.Wan3PrimeApiError('Not found', '', 404))
  render(<HappyWanForm publicationSourceId={123} model="happywan" credits={20} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Повтор недоступен')
  expect(screen.queryByRole('button', { name: 'Создать видео' })).not.toBeInTheDocument()
  expect(mock.quoteHappyWan).not.toHaveBeenCalled()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
})

test('HappyWan viewer selects a named photo option before a fresh quote and explicit launch', async () => {
  mock.fetchWan3PrimeRepeatPlan.mockResolvedValue({
    ok: true, source_feed_gen_id: 123, repeat_plan_hash: 'checked-catalog', recipe: initialHappyWanRecipe('happywan'),
    slots: [{ key: 'image:1', kind: 'image', role: 'reference', index: 1, binding: 'choice' }],
    repeat_user_fields: [{
      key: 'clothes', label: 'Одежда', type: 'text', required: true, max_length: 80,
      image_choices: [{ id: 'coat', label: 'Новое пальто', image_url: 'https://example.test/consented-choice.jpg' }],
    }],
  })
  mock.quoteHappyWan.mockResolvedValue({ ok: true, quote_hash: 'quote-photo', reserve_cost: 3, admin_free: false,
    auto_duration: false, tariff_missing: false, billing_duration_seconds: 5, source_video_duration_seconds: 0 })
  mock.generateHappyWan.mockResolvedValue({ ok: true, status: 'queued', model: 'happywan', internal_task_id: 'photo-task', reserve_cost: 3 })
  render(<HappyWanForm publicationSourceId={123} model="happywan" credits={20} />)
  const option = await screen.findByRole('button', { name: 'Новое пальто' })
  const check = screen.getByRole('button', { name: 'Проверить настройки' })
  expect(check).toBeDisabled()
  expect(mock.quoteHappyWan).not.toHaveBeenCalled()
  fireEvent.click(option)
  expect(check).toBeEnabled()
  fireEvent.click(check)
  const create = await screen.findByRole('button', { name: 'Создать видео' })
  expect(mock.quoteHappyWan.mock.calls[0][0].recipe).toMatchObject({
    source_feed_gen_id: 123, repeat_plan_hash: 'checked-catalog',
    repeat_user_values: { clothes: 'coat' }, reference_image_urls: [], repeat_replacements: {},
  })
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  fireEvent.click(create)
  await waitFor(() => expect(mock.generateHappyWan).toHaveBeenCalledTimes(1))
  expect(mock.generateHappyWan.mock.calls[0][0].quote_hash).toBe('quote-photo')
})
