import '@testing-library/jest-dom'
import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { TrendPhotoChoiceEditor } from '@/components/trend-photo-choice-editor'
import type { TrendUserField } from '@/lib/types'

jest.mock('@/components/repeat-image-options-editor', () => ({
  RepeatImageOptionsEditor: ({ privatePreview }: { privatePreview: boolean }) =>
    <span>{privatePreview ? 'Закрытое превью' : 'Обычное превью'}</span>,
}))

test.each([
  { modelLabel: 'Seedance', slots: [1, 2], slotLabelOffset: 0, privatePreview: false, keyPrefix: 'seedance_photo_' },
  { modelLabel: 'HappyWan', slots: [0, 1], slotLabelOffset: 1, privatePreview: true, keyPrefix: 'photo_option_' },
])('$modelLabel uses the shared editor without changing slot numbering or preview visibility', (config) => {
  function Form() {
    const [fields, setFields] = useState<TrendUserField[]>([])
    return <>
      <TrendPhotoChoiceEditor {...config} fields={fields} onChange={setFields} onBusyChange={() => {}} disabled={false} />
      <output>{JSON.stringify(fields.map(({ key, image_slot_index }) => [key, image_slot_index]))}</output>
    </>
  }

  render(<Form />)
  fireEvent.click(screen.getByRole('button', { name: 'Добавить параметр' }))
  expect(screen.getByLabelText('Какое фото заменить?')).toHaveValue(String(config.slots[0]))
  expect(screen.getByRole('option', { name: 'Фото 1' })).toBeVisible()
  expect(screen.getByText(config.privatePreview ? 'Закрытое превью' : 'Обычное превью')).toBeVisible()
  fireEvent.change(screen.getByLabelText('Какое фото заменить?'), { target: { value: String(config.slots[1]) } })
  expect(screen.getByText(JSON.stringify([[config.keyPrefix + '1', config.slots[1]]]))).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Удалить параметр' }))
  expect(screen.queryByLabelText('Какое фото заменить?')).not.toBeInTheDocument()
})
