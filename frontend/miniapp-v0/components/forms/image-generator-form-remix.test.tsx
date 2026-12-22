import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'

jest.mock('@/components/forms/model-select', () => ({
  ModelSelect: ({ value }: { value: string }) => <div data-testid="model">{value}</div>,
}))
jest.mock('@/components/forms/ratio-select', () => ({
  RatioSelect: ({ value }: { value: string }) => <div data-testid="ratio">{value}</div>,
}))
jest.mock('@/components/forms/quality-select', () => ({
  QualitySelect: ({ value }: { value: string }) => <div data-testid="quality">{value}</div>,
}))
jest.mock('@/components/forms/upload-area', () => ({
  UploadArea: ({ libraryFiles = [], onFilesChange, required }: {
    libraryFiles?: Array<{ id: string; name: string; url: string; type: string; size: number }>
    onFilesChange: (files: unknown[]) => void
    required?: boolean
  }) => <div data-testid="upload-area" data-required={required}>
    {libraryFiles.map(file => <button key={file.id} type="button" onClick={() => onFilesChange([file])}>{file.name}</button>)}
    <button type="button" onClick={() => onFilesChange([])}>Убрать своё фото</button>
  </div>,
}))

import { ImageGeneratorForm } from '@/components/forms/image-generator-form'
import type { ImageModel, PromptPreset } from '@/lib/types'

const models: ImageModel[] = [{
  id: 'test_image',
  label: 'Test image',
  description: 'test',
  cost: 1,
  ratios: ['1:1'],
  requires_reference: false,
  max_references: 4,
}]

const remixPreset: PromptPreset = {
  promptId: null,
  title: 'Повторить образ из ленты',
  prompt: 'AUTHOR SOURCE PROMPT MUST STAY SERVER-SIDE',
  model: 'test_image',
  ratio: '1:1',
  sourceFeedGenId: 42,
}

describe('ImageGeneratorForm feed remix', () => {
  it('requires an explicit personal photo and keeps the author prompt server-side with curated choices', async () => {
    const onSubmit = jest.fn().mockResolvedValue(false)
    const face = { id: 'face', name: 'Моё фото', type: 'image' as const,
      url: 'https://neuromixbot.com/uploads/refs/image/123/own.jpg', size: 1 }
    render(<ImageGeneratorForm models={models} onSubmit={onSubmit} savedReferences={[face]}
      promptPreset={{ ...remixPreset, imageRepeatSourceSlotCount: 0, initialReferences: [face], repeatUserFields: [{
        key: 'car', label: 'Машина', type: 'text',
        image_choices: [{ id: 'car', label: 'Чёрная машина', image_url: 'https://catalog.test/car.jpg' }],
      }] }} isSubmitting={false} credits={100} />)
    const launch = screen.getByRole('button', { name: /Повторить образ/i })
    fireEvent.click(screen.getByRole('button', { name: 'Чёрная машина' }))
    expect(launch).toBeDisabled()
    expect(screen.getByTestId('upload-area')).toHaveAttribute('data-required', 'true')
    expect(screen.getByText('Своё фото обязательно')).toBeInTheDocument()
    expect(screen.getByText('Добавьте одно своё фото')).toBeVisible()
    expect(screen.getByText('Обязательно', { exact: true })).toBeVisible()
    fireEvent.click(launch)
    expect(onSubmit).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Моё фото' }))
    expect(launch).toBeEnabled()
    fireEvent.click(launch)
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      sourceFeedGenId: 42, prompt: '', references: [face.url], repeatUserValues: { car: 'car' },
    })))
    expect(screen.queryByDisplayValue(remixPreset.prompt)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Убрать своё фото' }))
    expect(launch).toBeDisabled()
  })

  it('uses the textarea only for user changes and does not expose the author prompt as editable text', async () => {
    const onSubmit = jest.fn().mockResolvedValue(true)
    const consumed = jest.fn()

    render(
      <ImageGeneratorForm
        models={models}
        onSubmit={onSubmit}
        promptPreset={remixPreset}
        onPromptPresetConsumed={consumed}
        isSubmitting={false}
        credits={100}
      />,
    )

    await waitFor(() => expect(consumed).toHaveBeenCalled())

    const textarea = screen.getByRole('textbox')
    expect(textarea).toHaveValue('')
    expect(screen.getByText(/Основной замысел автора сохранится/i)).toBeInTheDocument()

    fireEvent.change(textarea, { target: { value: 'Сделай волосы блонд' } })
    fireEvent.click(screen.getByRole('button', { name: /Повторить образ/i }))

    await waitFor(() => expect(onSubmit).toHaveBeenCalled())
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      sourceFeedGenId: 42,
      prompt: 'Сделай волосы блонд',
    }))
  })

  it('requires admin-preview personalization values and submits only their keyed values', async () => {
    const onSubmit = jest.fn().mockResolvedValue(true)
    render(<ImageGeneratorForm models={models} onSubmit={onSubmit} promptPreset={{
      ...remixPreset,
      repeatUserFields: [
        { key: 'clothes', label: 'Одежда', type: 'text', required: true, choices: ['красное платье', 'чёрный костюм'] },
        { key: 'object', label: 'Предмет', type: 'text', required: true, choices: ['клубничный торт', 'букет'] },
      ],
    }} isSubmitting={false} credits={100} />)

    const launch = screen.getByRole('button', { name: /Повторить образ/i })
    expect(launch).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'красное платье' }))
    fireEvent.click(screen.getByRole('button', { name: 'клубничный торт' }))
    expect(screen.queryByText(/AUTHOR SOURCE PROMPT/)).not.toBeInTheDocument()
    fireEvent.click(launch)

    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      sourceFeedGenId: 42,
      repeatUserValues: { clothes: 'красное платье', object: 'клубничный торт' },
    })))
  })
})


describe.each(['seedream_edit', 'grok_imagine_i2i'])('%s server-owned repeat references', (modelId) => {
  const editModels: ImageModel[] = [{ ...models[0], id: modelId, requires_reference: true }]
  const privateRepeat: PromptPreset = {
    ...remixPreset,
    model: modelId,
    promptHidden: true,
    initialReferences: [],
  }

  it('submits an all-fixed repeat without exposing or requiring private reference URLs', async () => {
    const onSubmit = jest.fn().mockResolvedValue(true)
    render(<ImageGeneratorForm models={editModels} onSubmit={onSubmit} promptPreset={privateRepeat} isSubmitting={false} credits={100} />)

    const repeat = screen.getByRole('button', { name: /Повторить образ/i })
    expect(repeat).toBeEnabled()
    expect(screen.queryByText('Загрузите референс для этой модели')).not.toBeInTheDocument()
    expect(screen.queryByText('Минимум 1 обязателен')).not.toBeInTheDocument()
    expect(screen.getByRole('textbox')).toHaveValue('')
    expect(screen.queryByDisplayValue(privateRepeat.prompt)).not.toBeInTheDocument()
    fireEvent.click(repeat)

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      model: modelId, sourceFeedGenId: 42, prompt: '', references: [],
    }))
  })

  it('still requires a local reference for a standalone edit generation', () => {
    const onSubmit = jest.fn()
    render(<ImageGeneratorForm models={editModels} onSubmit={onSubmit} isSubmitting={false} credits={100} />)
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My standalone edit' } })

    const launch = screen.getByRole('button', { name: /Запустить фото/i })
    expect(launch).toBeDisabled()
    expect(screen.getByText('Загрузите референс для этой модели')).toBeInTheDocument()
    fireEvent.click(launch)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('preserves the ordered replacement references and source ID', async () => {
    const onSubmit = jest.fn().mockResolvedValue(true)
    const replacements = ['https://example.test/replacement-a.png', 'https://example.test/replacement-b.png']
    render(<ImageGeneratorForm models={editModels} onSubmit={onSubmit} promptPreset={{
      ...privateRepeat,
      initialReferences: replacements.map((url, index) => ({ id: String(index), name: `Replacement ${index + 1}`, type: 'image', url, size: 0 })),
    }} isSubmitting={false} credits={100} />)
    fireEvent.click(screen.getByRole('button', { name: /Повторить образ/i }))

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      sourceFeedGenId: 42, prompt: '', references: replacements,
    }))
  })
})


describe.each(['banana_3', 'nano-banana-3'])('hidden model links (%s)', (model) => {
  it('discards a stale remix preset instead of opening its editor or submitting a substitute', async () => {
    const onSubmit = jest.fn()
    const consumed = jest.fn()
    render(<ImageGeneratorForm models={models} onSubmit={onSubmit}
      promptPreset={{ ...remixPreset, model, quality: '4K' }}
      onPromptPresetConsumed={consumed} isSubmitting={false} credits={100} />)

    await waitFor(() => expect(consumed).toHaveBeenCalled())
    expect(screen.getByTestId('model')).toHaveTextContent('test_image')
    expect(screen.queryByRole('button', { name: /Повторить образ/i })).not.toBeInTheDocument()
    expect(screen.getByRole('textbox')).toHaveValue('')
    expect(onSubmit).not.toHaveBeenCalled()
  })
})

describe('photo repeat upload guidance', () => {
  it.each([
    [{ imageRepeatSourceSlotCount: 0 }, 'Загружать фото не нужно'],
    [{ imageRepeatReferencePermission: 'no_references' as const }, 'Загружать фото не нужно'],
    [{ imageRepeatSourceSlotCount: 1 }, 'Добавьте одно своё фото'],
    [{ imageRepeatSourceSlotCount: 2 }, 'Добавьте свои фото: 2'],
    [{ imageRepeatReferencePermission: 'not_granted' as const }, 'Проверьте поля ниже'],
    [{}, 'Проверьте поля ниже'],
  ])('does not infer upload requirements or permissions from missing metadata (%j)', (metadata, copy) => {
    render(<ImageGeneratorForm models={models} onSubmit={jest.fn()}
      promptPreset={{ ...remixPreset, ...metadata }} isSubmitting={false} credits={100} />)
    expect(screen.getByText(copy)).toBeVisible()
    expect(screen.queryByDisplayValue(remixPreset.prompt)).not.toBeInTheDocument()
  })
})
