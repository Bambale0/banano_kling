import '@testing-library/jest-dom'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { PartnerApprovalSheet } from '@/components/partner-approval-sheet'
import { executeMiniAppAction, fetchPartnerOverview } from '@/lib/api'
import { useApp } from '@/lib/app-context'
import { copyTextToClipboard } from '@/lib/clipboard'

jest.mock('recharts', () => {
  const Chart = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>
  return { ResponsiveContainer: Chart, AreaChart: Chart, Area: Chart, CartesianGrid: Chart, Tooltip: Chart, XAxis: Chart, YAxis: Chart }
})

jest.mock('lucide-react', () => {
  const Icon = (props: React.SVGProps<SVGSVGElement>) => <svg {...props} />
  return {
    BriefcaseBusiness: Icon,
    CheckCircle2: Icon,
    Copy: Icon,
    Loader2: Icon,
    RefreshCw: Icon,
    Send: Icon,
    ShieldCheck: Icon,
    XCircle: Icon,
  }
})

jest.mock('@/lib/api', () => ({
  executeMiniAppAction: jest.fn(),
  fetchPartnerOverview: jest.fn(),
}))

jest.mock('@/lib/clipboard', () => ({ copyTextToClipboard: jest.fn() }))

jest.mock('@/lib/app-context', () => ({
  useApp: jest.fn(),
}))

jest.mock('@/components/ui/sheet', () => ({
  Sheet: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  SheetContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  SheetHeader: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  SheetTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2>,
  SheetDescription: ({ children }: { children: React.ReactNode }) => <p>{children}</p>,
}))

jest.mock('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
}))

const mockedUseApp = useApp as jest.MockedFunction<typeof useApp>
const mockedFetchPartnerOverview = fetchPartnerOverview as jest.MockedFunction<typeof fetchPartnerOverview>
const mockedExecuteMiniAppAction = executeMiniAppAction as jest.MockedFunction<typeof executeMiniAppAction>

const overview = (status = 'partner') => ({
  is_partner: status === 'partner', referrals_count: 12, balance_rub: 345.5,
  prompt_repeat_balance_rub: 0, prompt_repeat_total_rub: 0, channel_url: '',
  referral_link: 'https://t.me/example_bot?startapp=ref_TESTCODE',
  referral_bot_link: 'https://t.me/example_bot?start=ref_TESTCODE',
  percent: 30, level2_percent: 7, status,
})

describe('PartnerApprovalSheet', () => {
  beforeEach(() => {
    jest.resetAllMocks()
    mockedUseApp.mockReturnValue({ activeWorkspace: 'partners', closeWorkspace: jest.fn() } as unknown as ReturnType<typeof useApp>)
  })

  it.each(['available', 'pending', 'rejected', 'approved', 'partner'])(
    'opens the cabinet without an application for historical status %s', async (status) => {
      mockedFetchPartnerOverview.mockResolvedValue(overview(status))
      render(<PartnerApprovalSheet />)
      expect(await screen.findByText('Ваш партнёрский кабинет')).toBeTruthy()
      expect(screen.getByText('http://localhost/login?web=1&ref=TESTCODE')).toBeTruthy()
      expect(screen.getByText(/1 уровня: 30%/)).toBeTruthy()
      expect(screen.getByRole('button', { name: 'Скопировать веб-ссылку' })).toBeTruthy()
      expect(screen.queryByRole('button', { name: /активировать|подать заявку/i })).toBeNull()
      expect(mockedExecuteMiniAppAction).not.toHaveBeenCalled()
    },
  )

  it('copies the independently labelled web and exact server bot links', async () => {
    mockedFetchPartnerOverview.mockResolvedValue(overview())
    jest.mocked(copyTextToClipboard).mockResolvedValue(undefined)
    render(<PartnerApprovalSheet />)
    const web = await screen.findByRole('button', { name: 'Скопировать веб-ссылку' })
    const bot = screen.getByRole('button', { name: 'Скопировать ссылку бота' })
    expect(screen.getByText('Веб-версия')).toBeVisible()
    expect(screen.getByText('Telegram-бот')).toBeVisible()
    fireEvent.click(web)
    fireEvent.click(bot)
    await waitFor(() => expect(copyTextToClipboard).toHaveBeenCalledTimes(2))
    expect(copyTextToClipboard).toHaveBeenNthCalledWith(1, 'http://localhost/login?web=1&ref=TESTCODE')
    expect(copyTextToClipboard).toHaveBeenNthCalledWith(2, 'https://t.me/example_bot?start=ref_TESTCODE')
    expect(mockedExecuteMiniAppAction).not.toHaveBeenCalled()
  })

  it('keeps the conditions and support copy available before a support contact is provided', async () => {
    mockedFetchPartnerOverview.mockResolvedValue(overview())
    render(<PartnerApprovalSheet />)
    const copy = await screen.findByText('Хотите увеличить процент? Напишите в поддержку. Каждую заявку рассматриваем индивидуально.')
    expect(copy).toBeVisible()
    expect(screen.queryByRole('link', { name: 'поддержку' })).not.toBeInTheDocument()
    expect(screen.getByText(/1 уровня: 30%/)).toBeVisible()
    expect(screen.getByText(/2 уровня: 7%/)).toBeVisible()
  })

  it('never falls back to a Telegram link or an untrusted URL for malformed platform referral', async () => {
    mockedFetchPartnerOverview.mockResolvedValue({
      ...overview(), referral_link: 'https://t.me/other_bot?startapp=bad_token',
      referral_bot_link: 'https://t.me.evil.test/example_bot?start=ref_TESTCODE',
    })
    render(<PartnerApprovalSheet />)
    expect(await screen.findByText('Ваш партнёрский кабинет')).toBeTruthy()
    expect(screen.getAllByText('Ссылка временно недоступна')).toHaveLength(2)
    expect(screen.queryByText(/https:\/\/t\.me/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Скопировать веб-ссылку' })).toBeDisabled()
  })

  it.each([0, 30, 40])('uses the server-provided individual commission %s without fallback', async (percent) => {
    mockedFetchPartnerOverview.mockResolvedValue({ ...overview(), percent })
    render(<PartnerApprovalSheet />)
    expect(await screen.findByText(new RegExp(`1 уровня: ${percent}%`))).toBeTruthy()
    expect(screen.getByText(/2 уровня: 7%/)).toBeTruthy()
  })

  it('displays an explicit zero L2 rate and branch exceptions from the server', async () => {
    mockedFetchPartnerOverview.mockResolvedValue({
      ...overview(), level2_percent: 0, level2_has_branch_overrides: true,
    })
    render(<PartnerApprovalSheet />)
    expect(await screen.findByText(/2 уровня: 0%/)).toBeTruthy()
    expect(screen.getByText('Для отдельных реферальных веток действуют индивидуальные ставки.')).toBeTruthy()
    expect(screen.queryByText(/2 уровня: 7%/)).toBeNull()
  })

  it('shows an error and retries without offering activation', async () => {
    mockedFetchPartnerOverview.mockRejectedValueOnce(new Error('Telegram auth failed')).mockResolvedValueOnce(overview())
    render(<PartnerApprovalSheet />)
    expect((await screen.findByRole('alert')).textContent).toContain('Telegram auth failed')
    expect(screen.queryByText('Ваш партнёрский кабинет')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
    expect(await screen.findByText('Ваш партнёрский кабинет')).toBeTruthy()
    expect(mockedFetchPartnerOverview).toHaveBeenCalledTimes(2)
    expect(mockedExecuteMiniAppAction).not.toHaveBeenCalled()
  })

  it('refreshes the current data without submitting applications', async () => {
    mockedFetchPartnerOverview.mockResolvedValueOnce(overview()).mockResolvedValueOnce({ ...overview(), referrals_count: 23 })
    render(<PartnerApprovalSheet />)
    await screen.findByText('Ваш партнёрский кабинет')
    fireEvent.click(screen.getByRole('button', { name: 'Обновить' }))
    expect(await screen.findByText('23')).toBeTruthy()
    expect(mockedExecuteMiniAppAction).not.toHaveBeenCalled()
  })

  it('ignores an interrupted request after closing and reopening', async () => {
    let finishOld!: (data: ReturnType<typeof overview>) => void
    mockedFetchPartnerOverview.mockReturnValueOnce(new Promise((resolve) => { finishOld = resolve }))
      .mockResolvedValueOnce({ ...overview(), referrals_count: 42 })
    const { rerender } = render(<PartnerApprovalSheet />)
    await waitFor(() => expect(mockedFetchPartnerOverview).toHaveBeenCalledTimes(1))
    mockedUseApp.mockReturnValue({ activeWorkspace: null, closeWorkspace: jest.fn() } as unknown as ReturnType<typeof useApp>)
    rerender(<PartnerApprovalSheet />)
    mockedUseApp.mockReturnValue({ activeWorkspace: 'partners', closeWorkspace: jest.fn() } as unknown as ReturnType<typeof useApp>)
    rerender(<PartnerApprovalSheet />)
    expect(await screen.findByText('42')).toBeTruthy()
    await act(async () => { finishOld({ ...overview(), referrals_count: 99 }) })
    expect(screen.getByText('42')).toBeTruthy()
    expect(screen.queryByText('99')).toBeNull()
  })

  it('disables copying while the server has no referral link', async () => {
    mockedFetchPartnerOverview.mockResolvedValue({ ...overview(), referral_link: '', referral_bot_link: '' })
    render(<PartnerApprovalSheet />)
    expect(await screen.findAllByText('Ссылка временно недоступна')).toHaveLength(2)
    expect((screen.getByRole('button', { name: 'Скопировать веб-ссылку' }) as HTMLButtonElement).disabled).toBe(true)
    expect(mockedExecuteMiniAppAction).not.toHaveBeenCalled()
  })
})


describe('ledger partner dashboard', () => {
  it('renders actual totals and warns about incomplete history without changing rates', async () => {
    jest.resetAllMocks()
    mockedUseApp.mockReturnValue({ activeWorkspace: 'partners', closeWorkspace: jest.fn() } as unknown as ReturnType<typeof useApp>)
    const line = { payments: 2, turnover_rub: 1234, commission_rub: 345 }
    const p = { level1: line, level2: { payments: 0, turnover_rub: 0, commission_rub: 0 }, turnover_rub: 1234, commission_rub: 345, repeat_rub: 0, income_rub: 345 }
    mockedFetchPartnerOverview.mockResolvedValue({
      ...overview(), percent: 0,
      dashboard: {
        timezone: 'Europe/Moscow', as_of: '2026-12-08',
        periods: { today: p, week: p, month: p, all: p }, chart: [],
        team_counts: { level1: 12, level2: 3 },
        available_rub: 245, balance_rub: 345, pending_rub: 100, withdrawn_rub: 0,
        recorded_turnover_rub: 1234, account_turnover_rub: 2000, ledger_totals_match: false,
        minimum_withdrawal_rub: 500, detail: 'team', level: 1, offset: 0, next_offset: null,
        entries: [{ id: '98', name: 'Реферал', payments: 2, turnover_rub: 1234, commission_rub: 345 }],
      },
    })
    render(<PartnerApprovalSheet />)
    expect(await screen.findByText('Доступно к выводу')).toBeTruthy()
    expect(screen.getByText('Реферал')).toBeTruthy()
    expect(screen.getByText(/Исторические счётчики не совпадают/)).toBeTruthy()
    expect(screen.getByText(/1 уровня: 0%/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Оформить вывод в Telegram' })).toBeDisabled()
    expect(mockedFetchPartnerOverview).toHaveBeenCalledWith(expect.objectContaining({ dashboard: true, detail: 'team', level: 1 }))
    fireEvent.click(screen.getByRole('button', { name: 'Покупки' }))
    await waitFor(() => expect(mockedFetchPartnerOverview).toHaveBeenCalledWith(expect.objectContaining({ detail: 'payments', offset: 0 })))
  })
})
