import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { WebGenerationPanel } from '../web-generation-panel'

const happywan = {
  id: 'happywan', label: 'HappyWan', type: 'video', enabled: true,
  ratios: ['adaptive', '9:16'], durations: [-1, 2, 5, 45], qualities: ['720P'],
  supported_modes: ['reference', 'text', 'first_frame', 'first_last', 'edit', 'extend'],
  max_references: 10, max_video_references: 10, max_audio_references: 10,
  max_prompt_length: 20000,
  happywan_defaults: { aspect_ratio: 'adaptive', duration: 5, resolution: '720P', audio: true },
}

test('HappyWan web uses server quote, one owned input and explicit submit', async () => {
  const prior = global.fetch
  const uploads: unknown[] = [], quotes: Record<string, unknown>[] = [], submits: Record<string, unknown>[] = []
  const result = (data: unknown) => Promise.resolve({ ok: true, json: async () => data })
  global.fetch = jest.fn((value, options) => {
    const url = String(value)
    if (url.endsWith('/models')) return result({ ok: true, enabled: true, models: [happywan] })
    if (url.endsWith('/reference')) {
      uploads.push(options?.body)
      return result({ ok: true, reference_id: 'wr_fake' })
    }
    if (url.endsWith('/quote')) {
      quotes.push(JSON.parse(String(options?.body)))
      return result({ ok: true, price: '27.5000' })
    }
    if (url.endsWith('/create')) {
      submits.push(JSON.parse(String(options?.body)))
      return result({ ok: true, task_id: 'web-synthetic' })
    }
    return result({ ok: true, assets: [] })
  }) as unknown as typeof fetch
  const mounted = render(<WebGenerationPanel onBalanceChanged={jest.fn()} onTaskChanged={jest.fn()} />)
  try {
    const scenario = await screen.findByLabelText('Режим HappyWan')
    expect((scenario as HTMLSelectElement).value).toBe('reference')
    expect(submits).toHaveLength(0)
    fireEvent.change(screen.getByLabelText('Видео-референс (до 10)'), {
      target: { files: [new File(['fixture'], 'source.mp4', { type: 'video/mp4' })] },
    })
    await screen.findByText('source.mp4')
    fireEvent.click(screen.getByLabelText('Озвучка видео'))
    const launch = await screen.findByRole('button', { name: 'Создать видео за 27.5 кредитов' })
    expect(uploads).toHaveLength(1)
    expect(quotes.at(-1)).toMatchObject({
      wan_scenario: 'reference', model: 'happywan', happywan_audio: false,
      video_reference_ids: ['wr_fake'],
    })
    expect(submits).toHaveLength(0)
    fireEvent.click(launch)
    await waitFor(() => expect(submits).toHaveLength(1))
    expect(submits[0]).toMatchObject({ expected_price: '27.5000', happywan_audio: false })
  } finally {
    mounted.unmount()
    global.fetch = prior
  }
})
