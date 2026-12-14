import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'

import { TrendRunnerDialog } from '@/components/trend-runner-dialog'
import { useApp, useOptionalApp } from '@/lib/app-context'
import { uploadFile } from '@/lib/api'
import {
  createTrendRunRequestId,
  quoteTrendVideo,
  runTrend,
  TrendRunRequestError,
} from '@/lib/trend-api'
import type { PromptItem } from '@/lib/types'

jest.mock('@/components/ui/dialog', () => ({
  Dialog: ({ children, onOpenChange }: { children: React.ReactNode; onOpenChange: (open: boolean) => void }) => (
    <div>
      <button type="button" aria-label="Снаружи редактора" onClick={() => onOpenChange(false)}>Outside</button>
      {children}
    </div>
  ),
  DialogContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2>,
}))

jest.mock('@/lib/app-context', () => ({
  useApp: jest.fn(),
  useOptionalApp: jest.fn(),
}))

jest.mock('@/lib/api', () => ({
  uploadFile: jest.fn(),
}))

jest.mock('@/lib/trend-api', () => {
  class MockTrendRunRequestError extends Error {
    retrySameRequest: boolean

    constructor(message: string, retrySameRequest: boolean) {
      super(message)
      this.retrySameRequest = retrySameRequest
    }
  }
  return {
    createTrendRunRequestId: jest.fn(() => 'trend-request-stable'),
    runTrend: jest.fn(),
    quoteTrendVideo: jest.fn(),
    runPinterestRepeatTrend: jest.fn(),
    TrendRunRequestError: MockTrendRunRequestError,
  }
})

const mockedUseApp = useApp as jest.MockedFunction<typeof useApp>
const mockedUseOptionalApp = useOptionalApp as jest.MockedFunction<typeof useOptionalApp>
const mockedUploadFile = uploadFile as jest.MockedFunction<typeof uploadFile>
const mockedRunTrend = runTrend as jest.MockedFunction<typeof runTrend>
const mockedQuoteTrendVideo = quoteTrendVideo as jest.MockedFunction<typeof quoteTrendVideo>
const mockedCreateTrendRunRequestId = createTrendRunRequestId as jest.MockedFunction<
  typeof createTrendRunRequestId
>

const trend: PromptItem = {
  id: 42,
  title: 'День рождения',
  description: 'Персональный birthday-ролик',
  prompt_text: '',
  category: 'video',
  tags: ['trend', 'trend-video'],
  uses_count: 0,
  likes: 0,
  repeat_cost: 20,
  preview_url: null,
  model: 'seedance_2',
  author_id: 1,
  status: 'approved',
  generation_settings: {
    kind: 'video',
    user_input: 'photo',
    model: 'seedance_2',
    ratio: '9:16',
    scenario: 'imgtxt',
    duration: 5,
    reference_count: 1,
    reference_labels: ['ВАШЕ ЛИЦО'],
    automatic_hidden_references: true,
    user_fields: [
      {
        key: 'Возраст',
        label: 'Возраст',
        type: 'number',
        required: true,
        max_length: 160,
      },
    ],
  },
}

describe('TrendRunnerDialog user fields', () => {
  beforeEach(() => {
    jest.clearAllMocks()
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: jest.fn(() => 'blob:preview'),
    })
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true,
      value: jest.fn(),
    })
    const appFixture = {
      state: { mode: 'live', user: { credits: 100, isAdmin: false }, paymentPackages: [] },
      isBalanceOpen: false,
      openBalance: jest.fn(),
      addTask: jest.fn(),
      setCredits: jest.fn(),
      setTaskDetail: jest.fn(),
      selectTask: jest.fn(),
      addSavedReference: jest.fn(),
    } as unknown as ReturnType<typeof useApp>
    mockedUseApp.mockReturnValue(appFixture)
    mockedUseOptionalApp.mockReturnValue(appFixture)
    mockedUploadFile.mockResolvedValue({
      id: 'ref-1',
      name: 'portrait.jpg',
      url: 'https://example.test/portrait.jpg',
      type: 'image',
      size: 123,
    })
    mockedQuoteTrendVideo.mockResolvedValue({
      ok: true, quote_only: true, cost: 20, quote_hash: 'verified-video-trend',
      source_video_seconds: 0, output_seconds: 5, billable_seconds: 5, admin_free: false,
    })
    mockedRunTrend.mockResolvedValue({
      task: {
        task_id: 'trend-task-1',
        type: 'video',
        model: 'seedance_2',
        model_label: 'Seedance 2.0',
        aspect_ratio: '9:16',
        status: 'pending',
        created_at: new Date(0).toISOString(),
        prompt_preview: '',
        cost: 4,
        duration: 5,
        prompt_hidden: true,
        prompt_actions_allowed: false,
      },
      credits: 96,
    })
  })

  it('keeps uploaded trend changes when the payment sheet receives outside clicks', () => {
    const fixture = mockedUseApp.getMockImplementation()?.() as ReturnType<typeof useApp>
    mockedUseApp.mockReturnValue({ ...fixture, isBalanceOpen: true })
    const onOpenChange = jest.fn()
    render(<TrendRunnerDialog trend={trend} open onOpenChange={onOpenChange} />)
    const ageInput = screen.getByRole('textbox', { name: /Возраст/ })
    fireEvent.change(ageInput, { target: { value: '31' } })
    fireEvent.click(screen.getByRole('button', { name: 'Снаружи редактора' }))
    expect(onOpenChange).not.toHaveBeenCalled()
    expect(ageInput).toHaveValue('31')
  })

  it('shows an empty admin-selected field and lets the user fill it', async () => {
    const { container } = render(
      <TrendRunnerDialog trend={trend} open onOpenChange={jest.fn()} />,
    )

    const ageInput = screen.getByRole('textbox', { name: /Возраст/ })
    expect(ageInput).toHaveValue('')
    expect(screen.getByText('Возраст *')).toBeInTheDocument()
    expect(screen.getByText(/Скрытый prompt останется скрытым/)).toBeInTheDocument()
    expect(screen.getByText(/Одежда, украшения, предметы.*применятся автоматически/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Рассчитать точную стоимость' })).toBeInTheDocument()

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(fileInput, {
      target: { files: [new File(['image'], 'portrait.jpg', { type: 'image/jpeg' })] },
    })
    await waitFor(() => expect(mockedUploadFile).toHaveBeenCalledTimes(1))

    fireEvent.change(ageInput, { target: { value: '31' } })
    const generateButton = screen.getByRole('button', { name: /Рассчитать точную стоимость|Подтвердить 20🍌 и запустить/ })
    await waitFor(() => expect(generateButton).toBeEnabled())
    fireEvent.click(generateButton)
    expect(mockedRunTrend).not.toHaveBeenCalled()
    await screen.findByRole('button', { name: /Подтвердить 20🍌 и запустить/ })
    fireEvent.click(generateButton)

    await waitFor(() =>
      expect(mockedRunTrend).toHaveBeenCalledWith(
        42,
        ['https://example.test/portrait.jpg'],
        { Возраст: '31' },
        expect.any(String),
        [],
        'verified-video-trend',
      ),
    )
    expect(screen.queryByText(/Birthday scene|Happy birthday/)).not.toBeInTheDocument()
  })

  it('blocks a new video launch below the confirmed price and allows an exact balance', async () => {
    const fixture = mockedUseApp.getMockImplementation()?.() as ReturnType<typeof useApp>
    const updateBalance = (credits: number) => {
      const updated = { ...fixture, state: { ...fixture.state, user: { ...fixture.state.user, credits } } }
      mockedUseApp.mockReturnValue(updated)
      mockedUseOptionalApp.mockReturnValue(updated)
    }
    updateBalance(19)
    const onOpenChange = jest.fn()
    const { container, rerender } = render(<TrendRunnerDialog trend={trend} open onOpenChange={onOpenChange} />)
    fireEvent.change(container.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [new File(['image'], 'portrait.jpg', { type: 'image/jpeg' })] },
    })
    fireEvent.change(screen.getByRole('textbox', { name: /Возраст/ }), { target: { value: '31' } })
    const quoteButton = screen.getByRole('button', { name: 'Рассчитать точную стоимость' })
    await waitFor(() => expect(quoteButton).toBeEnabled())
    fireEvent.click(quoteButton)
    const launch = await screen.findByRole('button', { name: /Подтвердить 20🍌 и запустить/ })
    expect(launch).toBeDisabled()
    expect(screen.getByText('Не хватает 1🍌')).toBeInTheDocument()
    fireEvent.click(launch)
    expect(mockedRunTrend).not.toHaveBeenCalled()

    updateBalance(20)
    rerender(<TrendRunnerDialog trend={trend} open onOpenChange={onOpenChange} />)
    expect(launch).toBeEnabled()
    fireEvent.click(launch)
    await waitFor(() => expect(mockedRunTrend).toHaveBeenCalledTimes(1))
  })

  it('reuses one client request id after a transient launch error', async () => {
    mockedRunTrend
      .mockRejectedValueOnce(new TrendRunRequestError('Временная ошибка', true))
      .mockResolvedValueOnce({
        task: {
          task_id: 'trend-task-retry',
          type: 'video',
          model: 'seedance_2',
          model_label: 'Seedance 2.0',
          aspect_ratio: '9:16',
          status: 'pending',
          created_at: new Date(0).toISOString(),
          prompt_preview: '',
          cost: 4,
          duration: 5,
          prompt_hidden: true,
          prompt_actions_allowed: false,
        },
        credits: 96,
      })

    const onOpenChange = jest.fn()
    const { container, rerender } = render(
      <TrendRunnerDialog trend={trend} open onOpenChange={onOpenChange} />,
    )
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(fileInput, {
      target: { files: [new File(['image'], 'portrait.jpg', { type: 'image/jpeg' })] },
    })
    await waitFor(() => expect(mockedUploadFile).toHaveBeenCalledTimes(1))
    fireEvent.change(screen.getByRole('textbox', { name: /Возраст/ }), {
      target: { value: '31' },
    })

    const generateButton = screen.getByRole('button', { name: /Рассчитать точную стоимость|Подтвердить 20🍌 и запустить/ })
    await waitFor(() => expect(generateButton).toBeEnabled())
    fireEvent.click(generateButton)
    await screen.findByRole('button', { name: /Подтвердить 20🍌 и запустить/ })
    fireEvent.click(generateButton)
    expect(await screen.findByText('Временная ошибка')).toBeInTheDocument()

    // The first request may have reserved credits before the response was lost.
    const fixture = mockedUseApp.getMockImplementation()?.() as ReturnType<typeof useApp>
    const updated = { ...fixture, state: { ...fixture.state, user: { ...fixture.state.user, credits: 0 } } }
    mockedUseApp.mockReturnValue(updated)
    mockedUseOptionalApp.mockReturnValue(updated)
    rerender(<TrendRunnerDialog trend={trend} open onOpenChange={onOpenChange} />)

    fireEvent.click(screen.getByRole('button', { name: /Рассчитать точную стоимость/ }))
    await screen.findByRole('button', { name: /Подтвердить 20🍌 и запустить/ })
    fireEvent.click(screen.getByRole('button', { name: /Подтвердить 20🍌 и запустить/ }))
    await waitFor(() => expect(mockedRunTrend).toHaveBeenCalledTimes(2))

    const firstId = mockedRunTrend.mock.calls[0][3]
    const secondId = mockedRunTrend.mock.calls[1][3]
    expect(firstId).toBe('trend-request-stable')
    expect(secondId).toBe(firstId)
    expect(mockedCreateTrendRunRequestId).toHaveBeenCalledTimes(1)
  })

  it('uploads and submits a replaceable Seedance video in its typed slot', async () => {
    const typedTrend: PromptItem = {
      ...trend,
      generation_settings: {
        ...trend.generation_settings!,
        reference_count: 2,
        reference_labels: ['ВАШЕ ЛИЦО', 'ВАШЕ ВИДЕО · @Video1'],
        reference_slots: [
          { media_type: 'image', position: 1, label: 'ВАШЕ ЛИЦО' },
          { media_type: 'video', position: 1, label: 'ВАШЕ ВИДЕО · @Video1' },
        ],
        user_fields: [],
      },
    }
    mockedUploadFile
      .mockResolvedValueOnce({
        id: 'face', name: 'face.jpg', url: 'https://example.test/face.jpg', type: 'image', size: 10,
      })
      .mockResolvedValueOnce({
        id: 'motion', name: 'motion.mp4', url: 'https://example.test/motion.mp4', type: 'video', size: 20,
      })

    const { container } = render(
      <TrendRunnerDialog trend={typedTrend} open onOpenChange={jest.fn()} />,
    )
    const inputs = Array.from(container.querySelectorAll('input[type="file"]'))
    fireEvent.change(inputs[0], {
      target: { files: [new File(['image'], 'face.jpg', { type: 'image/jpeg' })] },
    })
    await waitFor(() => expect(mockedUploadFile).toHaveBeenCalledWith('image_reference', expect.any(File)))
    await waitFor(() => expect(inputs[1]).not.toBeDisabled())
    fireEvent.change(inputs[1], {
      target: { files: [new File(['video'], 'motion.webm', { type: 'video/webm' })] },
    })
    expect(await screen.findByText(/не подходит для слота ВАШЕ ВИДЕО/i)).toBeInTheDocument()
    expect(mockedUploadFile).toHaveBeenCalledTimes(1)
    fireEvent.change(inputs[1], {
      target: { files: [new File(['video'], 'motion.mp4', { type: 'video/mp4' })] },
    })
    await waitFor(() => expect(mockedUploadFile).toHaveBeenCalledWith('video_reference', expect.any(File)))

    const generateButton = screen.getByRole('button', { name: /Рассчитать точную стоимость|Подтвердить 20🍌 и запустить/ })
    await waitFor(() => expect(generateButton).toBeEnabled())
    fireEvent.click(generateButton)
    await screen.findByRole('button', { name: /Подтвердить 20🍌 и запустить/ })
    fireEvent.click(generateButton)

    await waitFor(() => expect(mockedRunTrend).toHaveBeenCalledWith(
      42,
      ['https://example.test/face.jpg', 'https://example.test/motion.mp4'],
      {},
      expect.any(String),
      [
        { media_type: 'image', position: 1, url: 'https://example.test/face.jpg' },
        { media_type: 'video', position: 1, url: 'https://example.test/motion.mp4' },
      ],
      'verified-video-trend',
    ))
  })

  it.each(['seedance_2', 'seedance_2_5'])('%s chooses a published outfit and sends it in the exact reference slot without uploading it', async (model) => {
    const outfit = 'https://example.test/dress.jpg'
    const typedTrend: PromptItem = {
      ...trend,
      model,
      generation_settings: {
        ...trend.generation_settings!, model, reference_count: 2, user_fields: [],
        reference_slots: [
          { media_type: 'image', position: 1, label: 'ВАШЕ ЛИЦО' },
          { media_type: 'image', position: 2, label: 'Одежда', allow_custom_image: false,
            image_choices: [{ id: 'dress', label: 'Платье', image_url: outfit }] },
        ],
      },
    }
    const { container } = render(<TrendRunnerDialog trend={typedTrend} open onOpenChange={jest.fn()} />)
    const inputs = container.querySelectorAll('input[type="file"]')
    expect(inputs).toHaveLength(1)
    fireEvent.change(inputs[0], { target: { files: [new File(['image'], 'portrait.jpg', { type: 'image/jpeg' })] } })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Платье' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Платье' }))
    const generate = screen.getByRole('button', { name: 'Рассчитать точную стоимость' })
    await waitFor(() => expect(generate).toBeEnabled())
    fireEvent.click(generate)
    const confirm = await screen.findByRole('button', { name: /Подтвердить 20🍌 и запустить/ })
    fireEvent.click(confirm)
    const urls = ['https://example.test/portrait.jpg', outfit]
    const typed = [{ media_type: 'image', position: 1, url: urls[0] }, { media_type: 'image', position: 2, url: outfit }]
    expect(mockedQuoteTrendVideo).toHaveBeenCalledWith(42, urls, {}, typed)
    await waitFor(() => expect(mockedRunTrend).toHaveBeenCalledWith(42, urls, {}, expect.any(String), typed, 'verified-video-trend'))
    expect(mockedUploadFile).toHaveBeenCalledTimes(1)
  })

})
