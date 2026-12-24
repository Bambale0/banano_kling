import '@testing-library/jest-dom'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { HappyWanForm, initialHappyWanRecipe } from '@/components/forms/happywan-form'
import * as api from '@/lib/wan3-prime-api'
import { useOptionalApp } from '@/lib/app-context'

jest.mock('@/lib/app-context', () => ({ ...jest.requireActual('@/lib/app-context'), useOptionalApp: jest.fn() }))

jest.mock('@/lib/wan3-prime-api', () => ({
  ...jest.requireActual('@/lib/wan3-prime-api'),
  fetchWan3PrimeTrendPlan: jest.fn(), fetchWan3PrimeRepeatPlan: jest.fn(),
  uploadWan3PrimeReference: jest.fn(), quoteHappyWan: jest.fn(), generateHappyWan: jest.fn(), fetchHappyWanStatus: jest.fn(),
}))
const mock = api as jest.Mocked<typeof api>
beforeEach(() => { jest.clearAllMocks(); jest.mocked(useOptionalApp).mockReturnValue(null) })

test.each(['happywan', 'happywan_prime'] as const)('shows a provider-neutral %s label', model => {
  render(<HappyWanForm model={model} credits={20} />)
  expect(screen.getByText('Видео из ваших материалов', { exact: true })).toBeVisible()
  expect(screen.queryByText(/\bKIE\b/i)).not.toBeInTheDocument()
})

test.each(['happywan', 'happywan_prime'] as const)('opening a published %s restores settings and shows price automatically and submits only after one deliberate click', async model => {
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
  expect(screen.queryByText('Фото 1: материал автора')).not.toBeInTheDocument()
  const create = screen.getByRole('button', { name: 'Создать видео' })
  expect(create).toBeDisabled()
  expect(screen.queryByRole('button', { name: 'Проверить настройки' })).not.toBeInTheDocument()
  expect(mock.quoteHappyWan).not.toHaveBeenCalled()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('Загрузить: Видео 1'), { target: {
    files: [new File(['fixture'], 'viewer.mp4', { type: 'video/mp4' })],
  }})
  await waitFor(() => expect(create).toBeEnabled())
  expect(screen.getByText('Стоимость: 3 🍌')).toBeVisible()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  fireEvent.click(create)
  await waitFor(() => expect(mock.generateHappyWan).toHaveBeenCalledTimes(1))
  expect(mock.generateHappyWan.mock.calls[0][0].recipe).toMatchObject({
    model, trend_id: 42, repeat_plan_hash: 'recipe-v1', prompt: '', duration: 12,
    aspect_ratio: '21:9', reference_image_urls: [], reference_video_urls: [],
    repeat_replacements: { 'video:0': 'https://owned/viewer.mp4' },
  })
})

test.each(['happywan', 'happywan_prime'] as const)('shows author captions on exact uploaded photo positions in %s trend', async model => {
  mock.fetchWan3PrimeTrendPlan.mockResolvedValue({ ok: true, trend_id: 43, repeat_plan_hash: 'labels-v1',
    recipe: initialHappyWanRecipe(model), slots: [
      { key: 'image:0', kind: 'image', role: 'reference', index: 0, binding: 'upload', label: 'Ваше лицо' },
      { key: 'image:1', kind: 'image', role: 'reference', index: 1, binding: 'fixed' },
      { key: 'image:2', kind: 'image', role: 'reference', index: 2, binding: 'upload', label: 'Ваше лицо с макияжем' },
    ] })
  render(<HappyWanForm model={model} trendId={43} credits={20} />)
  expect(await screen.findByLabelText('Загрузить: Ваше лицо')).toBeVisible()
  expect(screen.getByLabelText('Загрузить: Ваше лицо с макияжем')).toBeVisible()
  expect(screen.queryByLabelText('Загрузить: Фото 2')).not.toBeInTheDocument()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
})

test('incomplete older feed recipes fail closed instead of opening a new job', async () => {
  mock.fetchWan3PrimeRepeatPlan.mockRejectedValue(new api.Wan3PrimeApiError('Not found', '', 404))
  render(<HappyWanForm publicationSourceId={123} model="happywan" credits={20} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Повтор недоступен')
  expect(screen.queryByRole('button', { name: 'Создать видео' })).not.toBeInTheDocument()
  expect(mock.quoteHappyWan).not.toHaveBeenCalled()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
})

test.each(['happywan', 'happywan_prime'] as const)('HappyWan %s viewer selects a named photo option before a fresh quote and explicit launch', async model => {
  mock.fetchWan3PrimeRepeatPlan.mockResolvedValue({
    ok: true, source_feed_gen_id: 123, repeat_plan_hash: 'checked-catalog', recipe: initialHappyWanRecipe(model),
    slots: [{ key: 'image:1', kind: 'image', role: 'reference', index: 1, binding: 'choice' }],
    repeat_user_fields: [{
      key: 'clothes', label: 'Одежда', type: 'text', required: true, max_length: 80,
      image_choices: [{ id: 'coat', label: 'Новое пальто', image_url: 'https://example.test/consented-choice.jpg' }],
    }],
  })
  mock.quoteHappyWan.mockResolvedValue({ ok: true, quote_hash: 'quote-photo', reserve_cost: 3, admin_free: false,
    auto_duration: false, tariff_missing: false, billing_duration_seconds: 5, source_video_duration_seconds: 0 })
  mock.generateHappyWan.mockResolvedValue({ ok: true, status: 'queued', model, internal_task_id: 'photo-task', reserve_cost: 3 })
  render(<HappyWanForm publicationSourceId={123} model={model} credits={20} />)
  const option = await screen.findByRole('button', { name: 'Новое пальто' })
  const create = screen.getByRole('button', { name: 'Создать видео' })
  expect(create).toBeDisabled()
  expect(screen.queryByRole('button', { name: 'Проверить настройки' })).not.toBeInTheDocument()
  expect(mock.quoteHappyWan).not.toHaveBeenCalled()
  fireEvent.click(option)
  await waitFor(() => expect(create).toBeEnabled())
  expect(mock.quoteHappyWan.mock.calls[0][0].recipe).toMatchObject({
    source_feed_gen_id: 123, repeat_plan_hash: 'checked-catalog',
    repeat_user_values: { clothes: 'coat' }, reference_image_urls: [], repeat_replacements: {},
  })
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  fireEvent.click(create)
  await waitFor(() => expect(mock.generateHappyWan).toHaveBeenCalledTimes(1))
  expect(mock.generateHappyWan.mock.calls[0][0].quote_hash).toBe('quote-photo')
})

function openTextDraft(model: 'happywan' | 'happywan_prime' = 'happywan') {
  render(<HappyWanForm model={model} credits={20} />)
  fireEvent.click(screen.getByRole('button', { name: 'PRO' }))
  fireEvent.click(screen.getByRole('button', { name: 'По тексту' }))
  const prompt = screen.getByLabelText('Что должно происходить?')
  fireEvent.change(prompt, { target: { value: 'Синтетическое движение' } })
  fireEvent.keyDown(prompt, { key: 'Enter', code: 'Enter' })
  return prompt
}

const exampleQuote = (cost: number, hash: string): api.Wan3PrimeQuoteResponse => ({
  ok: true, quote_hash: hash, reserve_cost: cost, admin_free: false,
  auto_duration: false, tariff_missing: false,
  billing_duration_seconds: 5, source_video_duration_seconds: 0,
})

test('price refresh after server rejects stale quote never sends at the newer price automatically', async () => {
  mock.quoteHappyWan.mockResolvedValueOnce(exampleQuote(3, 'old')).mockResolvedValue(exampleQuote(7, 'new'))
  mock.generateHappyWan.mockRejectedValueOnce(new api.Wan3PrimeApiError('Stale', 'stale_quote', 409))
    .mockResolvedValue({ ok: true, status: 'queued', model: 'happywan', internal_task_id: 'accepted', reserve_cost: 7 })
  openTextDraft()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  await screen.findByText('Стоимость: 3 🍌')
  fireEvent.click(screen.getByRole('button', { name: 'Создать видео' }))
  await screen.findByText('Стоимость: 7 🍌')
  expect(mock.generateHappyWan).toHaveBeenCalledTimes(1)
  expect(mock.generateHappyWan.mock.calls[0][0].quote_hash).toBe('old')
  fireEvent.click(screen.getByRole('button', { name: 'Создать видео' }))
  await screen.findByText('Видео принято в работу.')
  expect(mock.generateHappyWan).toHaveBeenCalledTimes(2)
  expect(mock.generateHappyWan.mock.calls[1][0].quote_hash).toBe('new')
})

test.each(['happywan', 'happywan_prime'] as const)('an uncertain result with an internal id uses read-only status without a second launch (%s)', async model => {
  mock.quoteHappyWan.mockResolvedValue(exampleQuote(3, 'quoted'))
  mock.generateHappyWan.mockResolvedValue({
    ok: true, status: 'unknown', model, internal_task_id: 'unconfirmed', reserve_cost: 3,
  })
  mock.fetchHappyWanStatus.mockResolvedValueOnce({ ok: true, internal_task_id: 'unconfirmed', status: 'accepted' })
  openTextDraft(model)
  await screen.findByText('Стоимость: 3 🍌')
  const launch = screen.getByRole('button', { name: 'Создать видео' })
  fireEvent.click(launch)
  fireEvent.click(launch)
  fireEvent.click(await screen.findByRole('button', { name: 'Проверить статус' }))
  await screen.findByText('Видео принято в работу.')
  expect(mock.generateHappyWan).toHaveBeenCalledTimes(1)
  expect(mock.fetchHappyWanStatus).toHaveBeenCalledWith('unconfirmed')
})

test.each(['happywan', 'happywan_prime'] as const)('a lost submit response without task id never re-posts generation (%s)', async model => {
  mock.quoteHappyWan.mockResolvedValue(exampleQuote(3, 'quoted'))
  mock.generateHappyWan.mockRejectedValue(new Error('Lost network response'))
  openTextDraft(model)
  await screen.findByText('Стоимость: 3 🍌')
  fireEvent.click(screen.getByRole('button', { name: 'Создать видео' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Проверьте историю')
  expect(screen.queryByRole('button', { name: 'Создать видео' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Проверить статус' })).not.toBeInTheDocument()
  expect(mock.generateHappyWan).toHaveBeenCalledTimes(1)
})

test('editing invalidates the displayed quote; a late response from an old draft cannot unlock launch', async () => {
  let completeOld: (quote: api.Wan3PrimeQuoteResponse) => void = () => {}
  mock.quoteHappyWan.mockImplementationOnce(() => new Promise(resolve => { completeOld = resolve }))
    .mockResolvedValue(exampleQuote(5, 'current'))
  const prompt = openTextDraft()
  await waitFor(() => expect(mock.quoteHappyWan).toHaveBeenCalledTimes(1))
  const create = screen.getByRole('button', { name: 'Создать видео' })
  expect(create).toBeDisabled()
  fireEvent.change(prompt, { target: { value: 'Изменённый промпт' } })
  expect(mock.quoteHappyWan.mock.calls[0][1]?.aborted).toBe(true)
  expect(create).toBeDisabled()
  fireEvent.click(create)
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  await screen.findByText('Стоимость: 5 🍌')
  await act(async () => completeOld(exampleQuote(9, 'obsolete')))
  expect(screen.queryByText('Стоимость: 9 🍌')).not.toBeInTheDocument()
  expect(create).toBeEnabled()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
})

test('leaving the editor before the debounce does not quote or launch in the other tab', () => {
  jest.useFakeTimers()
  try {
    const { rerender } = render(<HappyWanForm model="happywan" credits={20} />)
    fireEvent.click(screen.getByRole('button', { name: 'PRO' }))
    fireEvent.click(screen.getByRole('button', { name: 'По тексту' }))
    fireEvent.change(screen.getByLabelText('Что должно происходить?'), { target: { value: 'В ожидании' } })
    rerender(<section aria-label="Лента">Другая вкладка</section>)
    act(() => jest.runOnlyPendingTimers())
    expect(mock.quoteHappyWan).not.toHaveBeenCalled()
    expect(mock.generateHappyWan).not.toHaveBeenCalled()
  } finally { jest.useRealTimers() }
})

test.each(['trend', 'publication'] as const)('HappyWan %s offers the existing top-up after quote and never launches on balance change', async kind => {
  const openBalance = jest.fn()
  jest.mocked(useOptionalApp).mockReturnValue({
    state: { mode: 'live', user: { credits: 15.5, isAdmin: false }, paymentPackages: [
      { id: 'pack', name: 'Пакет', credits: 100, price_rub: 100, price_stars: 100 },
    ] }, openBalance,
  } as unknown as NonNullable<ReturnType<typeof useOptionalApp>>)
  const plan = {
    ok: true, repeat_plan_hash: 'payment-fixture', recipe: initialHappyWanRecipe('happywan'),
    slots: [{ key: 'image:0', kind: 'image' as const, role: 'reference' as const, index: 0, binding: 'fixed' as const }],
  }
  mock.fetchWan3PrimeTrendPlan.mockResolvedValue({ ...plan, trend_id: 42 })
  mock.fetchWan3PrimeRepeatPlan.mockResolvedValue({ ...plan, source_feed_gen_id: 42 })
  mock.quoteHappyWan.mockResolvedValue({
    ok: true, quote_hash: 'test-quote', reserve_cost: 75, admin_free: false,
    auto_duration: false, tariff_missing: false, billing_duration_seconds: 15, source_video_duration_seconds: 0,
  })
  const props = kind === 'trend' ? { trendId: 42 } : { publicationSourceId: 42 }
  const { rerender } = render(<HappyWanForm {...props} credits={15.5} />)
  expect(screen.queryByRole('region', { name: 'Пополнение для генерации' })).not.toBeInTheDocument()
  await screen.findByRole('region', { name: 'Пополнение для генерации' })
  expect(screen.getByText('Не хватает 59,5🍌')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Создать видео' })).toBeDisabled()
  expect(openBalance).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: /Купить 100🍌/ }))
  expect(openBalance).toHaveBeenCalledWith({ packageId: 'pack', requiredCredits: 75 })
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  rerender(<HappyWanForm {...props} credits={115.5} />)
  expect(screen.queryByRole('region', { name: 'Пополнение для генерации' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Создать видео' })).toBeEnabled()
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
})


test.each(['happywan', 'happywan_prime'] as const)('curated %s text and number fields survive quote and launch', async model => {
  mock.fetchWan3PrimeTrendPlan.mockResolvedValue({
    ok: true, trend_id: 42, repeat_plan_hash: 'scalar-recipe',
    recipe: initialHappyWanRecipe(model), slots: [],
    repeat_user_fields: [
      { key: 'name', label: 'Имя', type: 'text', required: true },
      { key: 'amount', label: 'Число', type: 'number', required: true },
    ],
  })
  mock.quoteHappyWan.mockResolvedValue(exampleQuote(3, 'scalar-quote'))
  mock.generateHappyWan.mockResolvedValue({ ok: true, status: 'queued', model, internal_task_id: 'scalar-task', reserve_cost: 3 })
  render(<HappyWanForm trendId={42} model={model} credits={20} />)
  const name = await screen.findByLabelText('Имя')
  const create = screen.getByRole('button', { name: 'Создать видео' })
  expect(create).toBeDisabled()
  fireEvent.change(name, { target: { value: 'Анна' } })
  expect(create).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Число'), { target: { value: '0' } })
  await waitFor(() => expect(create).toBeEnabled())
  expect(mock.quoteHappyWan.mock.calls[mock.quoteHappyWan.mock.calls.length - 1][0].recipe.repeat_user_values).toEqual({ name: 'Анна', amount: '0' })
  expect(mock.generateHappyWan).not.toHaveBeenCalled()
  fireEvent.click(create)
  await waitFor(() => expect(mock.generateHappyWan).toHaveBeenCalledTimes(1))
  expect(mock.generateHappyWan.mock.calls[0][0].recipe.repeat_user_values).toEqual({ name: 'Анна', amount: '0' })
})
