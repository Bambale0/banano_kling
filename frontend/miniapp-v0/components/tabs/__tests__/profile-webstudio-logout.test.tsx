import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { ProfileTab } from '../profile-tab'
import { useApp } from '@/lib/app-context'
import { fetchMyFeed, fetchPartnerOverview } from '@/lib/api'
jest.mock('@/lib/app-context', () => ({ useApp: jest.fn() }))
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  fetchMyFeed: jest.fn(),
  fetchProfileFeed: jest.fn(),
  fetchPartnerOverview: jest.fn(),
}))
jest.mock('@/components/personal-reference-library', () => ({
  PersonalReferenceLibrary: () => null,
}))
jest.mock('@/components/shared-account-preview', () => ({
  SharedAccountPreview: () => null,
}))
const mockedApp = useApp as jest.Mock
const mockedMyFeed = fetchMyFeed as jest.Mock
const mockedStats = fetchPartnerOverview as jest.Mock
const fakeState = {
  mode: 'live',
  user: {
    telegramId: 424242, username: 'webstudio', firstName: 'Web',
    lastName: 'Account', credits: 100, isAdmin: false, referralCode: '',
    photoUrl: '', channelUrl: '', botUsername: 'neuromixx_bot',
    promptRepeatBalanceRub: 0, promptRepeatTotalRub: 0,
  },
  recentTasks: [], videoModels: [], imageModels: [],
}
beforeEach(() => {
  jest.clearAllMocks()
  window.sessionStorage.clear()
  window.history.replaceState({}, '', '/mini-app/')
  window.Telegram = undefined
  delete window.__BANANO_BROWSER_SIGNOUT__
  delete window.__BANANO_PLATFORM_INIT_DATA__
  delete window.__BANANO_TG_INIT_DATA__
  mockedMyFeed.mockResolvedValue([])
  mockedStats.mockResolvedValue({ prompt_repeat_balance_rub: 0, prompt_repeat_total_rub: 0 })
  mockedApp.mockReturnValue({
    state: fakeState, viewedProfileCode: null, feedDeepLink: null,
    consumeFeedDeepLink: jest.fn(), setActiveTab: jest.fn(),
    setPromptPreset: jest.fn(), setVideoPromptPreset: jest.fn(),
  })
})
it('renders webstudio logout on the own profile', async () => {
  window.__BANANO_TG_INIT_DATA__ = 'query_id=webstudio_' + 'w'.repeat(32) + '&auth_date=1795100000&hash=test'
  render(<ProfileTab />)
  expect(await screen.findByRole('button', { name: 'Выйти из аккаунта' })).toBeTruthy()
})
it('never renders a website logout in native Telegram', async () => {
  window.__BANANO_TG_INIT_DATA__ = 'query_id=AAE123&auth_date=1795100000&hash=test'
  render(<ProfileTab />)
  await waitFor(() => expect(mockedMyFeed).toHaveBeenCalled())
  expect(screen.queryByRole('button', { name: 'Выйти из аккаунта' })).toBeNull()
})


it('publishes the actual website profile URL without Telegram deep link', async () => {
  mockedApp.mockReturnValue({
    state: { ...fakeState, user: { ...fakeState.user, referralCode: 'SEL4DQAP' } },
    viewedProfileCode: null, feedDeepLink: null, consumeFeedDeepLink: jest.fn(),
    setActiveTab: jest.fn(), setPromptPreset: jest.fn(), setVideoPromptPreset: jest.fn(),
  })
  render(<ProfileTab />)
  expect(await screen.findByText('http://localhost/mini-app/?web=1&profile=SEL4DQAP&ref=SEL4DQAP'))
    .toBeInTheDocument()
  expect(screen.queryByText(/https:\/\/t\.me/)).not.toBeInTheDocument()
})

it('shows a successfully cached profile thumbnail even when load fired before React attached', async () => {
  const complete = jest.spyOn(HTMLImageElement.prototype, 'complete', 'get').mockReturnValue(true)
  const width = jest.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(160)
  try {
    mockedMyFeed.mockResolvedValue([{ id: 401, task_id: 'photo-fixture', model: 'banana_pro',
      gen_type: 'image', result_url: 'https://example.test/loaded.png', result_urls: [],
      publication_scope: 'feed', is_profile_visible: true, is_mine: true,
      likes_count: 7, shares_count: 5, remixes: 23, created_at: '2026-12-19T13:00:00Z' }])
    render(<ProfileTab />)
    const card = (await screen.findByLabelText('Повторов: 23')).closest('article')
    expect(card?.querySelector('img')).toHaveClass('opacity-100')
  } finally {
    complete.mockRestore()
    width.mockRestore()
  }
})

it('keeps an unloaded thumbnail hidden and recovers through the original image on preview failure', async () => {
  const complete = jest.spyOn(HTMLImageElement.prototype, 'complete', 'get').mockReturnValue(false)
  const width = jest.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(0)
  try {
    mockedMyFeed.mockResolvedValue([{ id: 401, task_id: 'photo-fixture', model: 'banana_pro',
      gen_type: 'image', result_url: 'https://example.test/original.png',
      preview_url: 'https://example.test/preview.png', result_urls: [],
      publication_scope: 'feed', is_profile_visible: true, is_mine: true,
      likes_count: 7, shares_count: 5, remixes: 23, created_at: '2026-12-19T13:00:00Z' }])
    render(<ProfileTab />)
    const card = (await screen.findByLabelText('Повторов: 23')).closest('article')!
    expect(card.querySelector('img')).toHaveAttribute('src', 'https://example.test/preview.png')
    expect(card.querySelector('img')).toHaveClass('opacity-0')
    fireEvent.error(card.querySelector('img')!)
    expect(card.querySelector('img')).toHaveAttribute('src', 'https://example.test/original.png')
    expect(card.querySelector('img')).toHaveClass('opacity-0')
    fireEvent.load(card.querySelector('img')!)
    expect(card.querySelector('img')).toHaveClass('opacity-100')
  } finally {
    complete.mockRestore()
    width.mockRestore()
  }
})
