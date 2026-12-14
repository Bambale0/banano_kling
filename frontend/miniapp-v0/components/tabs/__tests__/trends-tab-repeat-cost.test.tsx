import '@testing-library/jest-dom'
import { fireEvent, render, screen } from '@testing-library/react'

import { TrendsTab } from '@/components/tabs/trends-tab'
import { useApp } from '@/lib/app-context'
import { fetchPrompts } from '@/lib/api'
import type { PromptItem } from '@/lib/types'
import { genjutsuCall } from '@/lib/genjutsu-api'
import { fetchTrendCatalog, ShowcaseApiError } from '@/lib/trend-catalog-api'

jest.mock('@/lib/app-context', () => ({
  useApp: jest.fn(),
}))

jest.mock('@/lib/api', () => ({
  fetchPrompts: jest.fn(),
  fetchPromptLink: jest.fn(),
  deactivatePrompt: jest.fn(),
  submitPrompt: jest.fn(),
  uploadFile: jest.fn(),
}))

jest.mock('@/lib/trend-catalog-api', () => ({
  ...jest.requireActual('@/lib/trend-catalog-api'),
  fetchTrendCatalog: jest.fn(),
}))

jest.mock('@/lib/trend-admin-api', () => ({
  updateTrendPreview: jest.fn(),
}))

jest.mock('@/lib/genjutsu-api', () => ({
  genjutsuCall: jest.fn(),
  openGenjutsu: jest.fn(),
}))

jest.mock('@/components/trend-runner-dialog', () => ({
  TrendRunnerDialog: () => null,
}))

const mockedFetchTrendCatalog = jest.mocked(fetchTrendCatalog)
const mockedUseApp = useApp as jest.MockedFunction<typeof useApp>
const mockedFetchPrompts = fetchPrompts as jest.MockedFunction<typeof fetchPrompts>
const mockedGenjutsuCall = genjutsuCall as jest.MockedFunction<typeof genjutsuCall>

const trend: PromptItem = {
  id: 1606,
  title: 'Фото для видео тренда',
  description: 'Фото-шаблон',
  prompt_text: '',
  category: 'photo',
  tags: ['trend'],
  uses_count: 0,
  likes: 0,
  repeat_cost: 1.5,
  preview_url: null,
  model: 'banana_pro',
  author_id: 1,
  status: 'approved',
  generation_settings: {
    kind: 'image',
    user_input: 'photo',
    model: 'banana_pro',
    ratio: '1:1',
    quality: '2K',
    count: 1,
  },
}

describe('TrendsTab repeat pricing', () => {
  beforeEach(() => {
    jest.clearAllMocks()
    mockedUseApp.mockReturnValue({
      state: {
        mode: 'live',
        user: { isAdmin: false },
        imageModels: [
          {
            id: 'banana_pro',
            label: 'Nano Banana Pro',
            description: '',
            cost: 1.5,
            ratios: ['1:1'],
            requires_reference: false,
            max_references: 14,
          },
        ],
        videoModels: [],
      },
      trendToRun: null,
      setTrendToRun: jest.fn(),
    } as unknown as ReturnType<typeof useApp>)
    mockedFetchTrendCatalog.mockRejectedValue(new ShowcaseApiError('Legacy catalog', 404, 'not_found'))
    mockedFetchPrompts.mockResolvedValue([trend])
  })

  it('shows the backend-provided repeat price on the trend card', async () => {
    render(<TrendsTab />)

    expect(
      await screen.findByRole('button', { name: 'Повторить · 1.5🍌' }),
    ).toBeInTheDocument()
  })
  it('loads the live Genjutsu recipe price for trend cards', async () => {
    const recipeId = 'a'.repeat(32)
    mockedFetchPrompts.mockResolvedValue([{
      ...trend,
      id: 1707,
      title: 'Genjutsu trend',
      category: 'video',
      tags: ['trend', 'trend-video'],
      model: 'genjutsu',
      repeat_cost: null,
      generation_settings: {
        kind: 'video', user_input: 'photo', model: 'genjutsu', ratio: '16:9',
        genjutsu_recipe_id: recipeId,
      },
    }])
    mockedGenjutsuCall.mockResolvedValue({ costs: { [recipeId]: 27 } } as never)

    render(<TrendsTab />)

    expect(await screen.findByRole('button', { name: 'Повторить · 27🍌' })).toBeInTheDocument()
    expect(mockedGenjutsuCall).toHaveBeenCalledWith('recipe_costs', { recipe_ids: [recipeId] })
  })


  it.each([[40, false], [16, false], [40, true], [16, true]])(
    'renders the one server HappyWan price %s on the card and repeat modal (admin=%s)',
    async (price, isAdmin) => {
      const app = mockedUseApp()
      mockedUseApp.mockReturnValue({ ...app, state: { ...app.state, user: { ...app.state.user, isAdmin } } })

      mockedFetchTrendCatalog.mockResolvedValue([{
        id: 1, title: 'Видео', emoji: '', sort_order: 0, is_visible: true, revision: 1, total: 1,
        items: [{
          ...trend,
          id: 2907,
          title: 'Цветок',
          category: 'video',
          model: undefined,
          repeat_cost: price,
          generation_settings: { kind: 'video', model: '', happywan_recipe: true, ratio: '9:16' },
        }],
      }])
      render(<TrendsTab />)
      expect(await screen.findByText('Цветок')).toBeInTheDocument()
      const card = await screen.findByRole('button', { name: 'Открыть тренд Цветок' })
      expect(card).toHaveTextContent(price + '🍌')
      fireEvent.click(card)
      expect(await screen.findByRole('button', { name: `Повторить · ${price}🍌` })).toBeInTheDocument()
      expect(screen.queryByText(/бесплатно|админский повтор/i)).not.toBeInTheDocument()
      if (isAdmin) {
        expect(screen.getByRole('button', { name: 'Убрать тренд' })).toBeInTheDocument()
      } else {
        expect(screen.queryByRole('button', { name: 'Убрать тренд' })).not.toBeInTheDocument()
      }
    },
  )
})
