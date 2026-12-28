import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { TrendContentEditor } from '../trend-content-editor'
import { trendContent } from '@/lib/trend-admin-api'

jest.mock('@/lib/trend-admin-api', () => ({ trendContent: jest.fn() }))
const api = jest.mocked(trendContent)
const content = { id: 42, title: 'Старое название', prompt_text: 'Use @Image1 in garden', prompt_editable: true, revision: 'v1' }
beforeEach(() => { jest.clearAllMocks(); api.mockResolvedValue(content) })

test('loads private prompt, saves title and prompt without requiring preview upload', async () => {
  const onSaved = jest.fn().mockResolvedValue(undefined)
  render(<TrendContentEditor trendId={42} disabled={false} onSaved={onSaved} />)
  expect(await screen.findByDisplayValue(content.prompt_text)).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Название тренда'), { target: { value: 'Новое название' } })
  fireEvent.change(screen.getByLabelText('Промпт тренда'), { target: { value: 'Use @Image1 on beach' } })
  api.mockResolvedValueOnce({ ...content, title: 'Новое название', prompt_text: 'Use @Image1 on beach', revision: 'v2' })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить название и промпт' }))
  await waitFor(() => expect(api).toHaveBeenLastCalledWith(42, { title: 'Новое название', prompt_text: 'Use @Image1 on beach', revision: 'v1' }))
  expect(await screen.findByText('Изменения сохранены')).toBeInTheDocument()
  expect(onSaved).toHaveBeenCalledWith('Новое название')
})

test('keeps edits visible when save fails', async () => {
  render(<TrendContentEditor trendId={42} disabled={false} onSaved={jest.fn()} />)
  await screen.findByDisplayValue(content.prompt_text)
  fireEvent.change(screen.getByLabelText('Название тренда'), { target: { value: 'Не потерять' } })
  api.mockRejectedValueOnce(new Error('Тренд уже изменён'))
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить название и промпт' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Тренд уже изменён')
  expect(screen.getByDisplayValue('Не потерять')).toBeInTheDocument()
})

test('a denied read never reveals text fields', async () => {
  api.mockRejectedValueOnce(new Error('Нет доступа'))
  render(<TrendContentEditor trendId={42} disabled={false} onSaved={jest.fn()} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Нет доступа')
  expect(screen.queryByLabelText('Промпт тренда')).not.toBeInTheDocument()
})

test('a locked editor describes and saves only title', async () => {
  const locked = { ...content, prompt_text: '', prompt_editable: false }
  api.mockResolvedValue(locked)
  render(<TrendContentEditor trendId={42} disabled={false} onSaved={jest.fn().mockResolvedValue(undefined)} />)
  const button = await screen.findByRole('button', { name: /^Сохранить название$/ })
  expect(screen.queryByLabelText('Промпт тренда')).not.toBeInTheDocument()
  fireEvent.click(button)
  await waitFor(() => expect(api).toHaveBeenLastCalledWith(42, { title: locked.title, revision: locked.revision }))
})

test('renames an actual upload slot and reopens its stored caption', async () => {
  const withPhotos = { ...content, photo_slots: [{ key: 'image:0', placeholder: 'Фото 1', label: '' },
    { key: 'image:2', placeholder: 'Фото 3', label: 'Ваше лицо' }] }
  api.mockResolvedValueOnce(withPhotos)
  render(<TrendContentEditor trendId={42} disabled={false} onSaved={jest.fn().mockResolvedValue(undefined)} />)
  const third = await screen.findByLabelText('Подпись фото: Фото 3')
  expect(third).toHaveValue('Ваше лицо')
  expect(screen.queryByLabelText('Подпись фото: Фото 2')).not.toBeInTheDocument()
  fireEvent.change(third, { target: { value: 'Ваше лицо с макияжем' } })
  api.mockResolvedValueOnce({ ...withPhotos, revision: 'v2', photo_slots: [withPhotos.photo_slots[0], { ...withPhotos.photo_slots[1], label: 'Ваше лицо с макияжем' }] })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить изменения' }))
  await waitFor(() => expect(api).toHaveBeenLastCalledWith(42, { title: content.title, prompt_text: content.prompt_text, revision: 'v1', photo_slot_labels: { 'image:2': 'Ваше лицо с макияжем' } }))
  expect(await screen.findByText('Изменения сохранены')).toBeInTheDocument()
  expect(screen.getByLabelText('Подпись фото: Фото 3')).toHaveValue('Ваше лицо с макияжем')
})

test('admin can choose a compatible model and save without changing the preview', async () => {
  const available = { ...content, model: 'banana_pro', model_label: 'Nano Banana Pro',
    model_options: [{ id: 'banana_2', label: 'Nano Banana 2', summary: '1:1 · 2K' }] }
  api.mockResolvedValueOnce(available)
  const onSaved = jest.fn().mockResolvedValue(undefined)
  render(<TrendContentEditor trendId={42} disabled={false} onSaved={onSaved} />)
  const select = await screen.findByLabelText('Модель тренда')
  expect(select).toHaveValue('banana_pro')
  fireEvent.change(select, { target: { value: 'banana_2' } })
  expect(screen.getByText('1:1 · 2K')).toBeInTheDocument()
  api.mockResolvedValueOnce({ ...available, model: 'banana_2', revision: 'v2', model_label: 'Nano Banana 2', model_options: [] })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить изменения' }))
  await waitFor(() => expect(api).toHaveBeenLastCalledWith(42, {
    title: content.title, prompt_text: content.prompt_text, revision: 'v1', model: 'banana_2',
  }))
  expect(await screen.findByText('Изменения сохранены')).toBeInTheDocument()
})
