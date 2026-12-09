import '@testing-library/jest-dom'
import { fireEvent, render, screen, within } from '@testing-library/react'

import { ModelSelect } from './model-select'

const models = [
  { id: 'wan_3_prime', label: 'Wan 3.0 Video Prime', description: 'new', cost: 5 },
  { id: 'seedance_2_5', label: 'Seedance 2.5', description: 'video', cost: 3 },
  { id: 'grok_imagine', label: 'Grok Imagine', description: 'xai', cost: 2 },
  { id: 'v3_pro', label: 'Kling Pro', description: 'kling', cost: 4 },
  { id: 'future_video_model', label: 'Future Model', description: 'unknown', cost: 7 },
]

test('filters models by real groups and keeps unknown models in Russian other group', () => {
  const onChange = jest.fn()
  render(<ModelSelect models={models} value="wan_3_prime" onChange={onChange} />)

  fireEvent.click(screen.getByRole('button', { name: /Wan 3\.0 Video Prime/i }))
  fireEvent.click(screen.getByRole('button', { name: 'Grok' }))

  let popup = screen.getByTestId('model-select-menu')
  expect(within(popup).getByText('Grok Imagine')).toBeInTheDocument()
  expect(within(popup).queryByText('Wan 3.0 Video Prime')).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Другое' }))
  popup = screen.getByTestId('model-select-menu')
  expect(within(popup).getByText('Future Model')).toBeInTheDocument()
  expect(within(popup).queryByText('Grok Imagine')).not.toBeInTheDocument()
})

test('searches within selected family and can choose the selected model', () => {
  const onChange = jest.fn()
  render(<ModelSelect models={models} value="seedance_2_5" onChange={onChange} />)

  fireEvent.click(screen.getByRole('button', { name: /Seedance 2\.5/i }))
  fireEvent.click(screen.getByRole('button', { name: 'Все' }))
  fireEvent.change(screen.getByPlaceholderText('Поиск модели'), { target: { value: 'kling' } })
  fireEvent.click(screen.getByRole('button', { name: /Kling Pro/i }))

  expect(onChange).toHaveBeenCalledWith('v3_pro')
})

test('paginates long groups instead of rendering one uninterrupted list', () => {
  const many = Array.from({ length: 10 }, (_, index) => ({
    id: `seedance_extra_${index}`,
    label: `Seedance Extra ${index}`,
    description: 'bulk',
    cost: index,
  }))
  render(<ModelSelect models={[...models, ...many]} value="seedance_2_5" onChange={jest.fn()} />)

  fireEvent.click(screen.getByRole('button', { name: /Seedance 2\.5/i }))
  fireEvent.click(screen.getByRole('button', { name: 'Seedance' }))

  expect(screen.getByText('1/2')).toBeInTheDocument()
  const popup = screen.getByTestId('model-select-menu')
  expect(within(popup).queryByText('Seedance Extra 9')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Дальше' }))
  expect(screen.getByText('Seedance Extra 9')).toBeInTheDocument()
})


test('HappyWan promotion appears first with fire badges and has its own family, hides the Veo tab and preserves Veo search', () => {
  const promoted = [
    { id: 'happywan', label: 'HappyWan', description: 'Video' },
    { id: 'happywan_prime', label: 'HappyWan Prime', description: 'Video' },
    { id: 'veo3', label: 'Veo 3.1', description: 'Video' },
  ]
  const onChange = jest.fn()
  render(<ModelSelect models={[...models, ...promoted]} value="wan_3_prime" onChange={onChange} />)
  fireEvent.click(screen.getByRole('button', { name: /Wan 3\.0 Video Prime/i }))
  const menu = within(screen.getByTestId('model-select-menu'))
  const first = menu.getByRole('button', { name: /^HappyWan 🔥 NEW/ })
  const prime = menu.getByRole('button', { name: /^HappyWan Prime 🔥 NEW/ })
  const wan = menu.getByRole('button', { name: /^Wan 3\.0 Video Prime/ })
  expect(first.compareDocumentPosition(wan) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(prime.compareDocumentPosition(wan) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(menu.getAllByText('🔥 NEW')).toHaveLength(2)
  fireEvent.click(menu.getByRole('button', { name: 'Kling' }))
  expect(menu.getByText('Kling Pro')).toBeInTheDocument()
  expect(menu.queryByRole('button', { name: 'Veo' })).not.toBeInTheDocument()
  fireEvent.click(menu.getByRole('button', { name: 'Все' }))
  fireEvent.change(menu.getByLabelText('Поиск модели'), { target: { value: 'Veo' } })
  expect(menu.getByText('Veo 3.1')).toBeInTheDocument()
  fireEvent.change(menu.getByLabelText('Поиск модели'), { target: { value: '' } })
  fireEvent.click(menu.getByRole('button', { name: 'Wan' }))
  expect(menu.queryByText('HappyWan')).not.toBeInTheDocument()
  fireEvent.click(menu.getByRole('button', { name: '🔥 HappyWan' }))
  expect(menu.getByText('HappyWan')).toBeInTheDocument()
  expect(menu.queryByText('Wan 3.0 Video Prime')).not.toBeInTheDocument()
  fireEvent.click(menu.getByRole('button', { name: /^HappyWan Prime/ }))
  expect(onChange).toHaveBeenCalledWith('happywan_prime')
})

test('adds HOT only to Nano Banana 3 in the selected control and popup without changing price or selection', () => {
  const available = [
    { id: 'banana_3', label: 'Nano Banana 3', description: 'Photo', cost: 2 },
    { id: 'banana_2', label: 'Nano Banana 2.1', description: 'Photo', cost: 2 },
    { id: 'happywan', label: 'HappyWan', description: 'Video' },
  ]
  const onChange = jest.fn()
  render(<ModelSelect models={available} value="banana_3" onChange={onChange} />)
  const trigger = screen.getByRole('button', { name: /^Nano Banana 3 HOT/ })
  expect(within(trigger).getByText('2')).toBeInTheDocument()
  fireEvent.click(trigger)
  const menu = within(screen.getByTestId('model-select-menu'))
  expect(menu.getAllByText('HOT')).toHaveLength(1)
  expect(menu.getByRole('button', { name: /^Nano Banana 3 HOT/ })).toBeVisible()
  expect(menu.getByRole('button', { name: /^Nano Banana 2\.1 Photo/ })).toBeVisible()
  expect(menu.getByRole('button', { name: /^HappyWan 🔥 NEW/ })).toBeVisible()
  fireEvent.click(menu.getByRole('button', { name: /^Nano Banana 3 HOT/ }))
  expect(onChange).toHaveBeenCalledWith('banana_3')
})
