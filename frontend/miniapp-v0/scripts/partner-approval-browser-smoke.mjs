import { mkdir } from 'node:fs/promises'
import { chromium, webkit } from 'playwright'

const baseUrl = process.env.PARTNER_BROWSER_URL || 'http://127.0.0.1:4173/mini-app/'
const referralLink = 'https://t.me/example_bot?start=ref_BROWSERTEST'
const expectedWebReferral = new URL('/login?web=1&ref=BROWSERTEST', baseUrl).toString()
let partnerStatus = 'partner'
let firstLinePercent = 30
let secondLinePercent = 7
let hasBranchOverrides = false
let applyCalls = 0
let overviewCalls = 0
let expandedDashboard = false
let lastQuery = {}
const line1 = { payments: 2, turnover_rub: 1234, commission_rub: 345 }
const line2 = { payments: 1, turnover_rub: 100, commission_rub: 7 }
const period = { level1: line1, level2: line2, turnover_rub: 1334, commission_rub: 352, repeat_rub: 5, income_rub: 357, purchase_count: 3, repeat_count: 1 }
function fixture(query) {
  const detail = query.detail || 'team'
  const level = query.level || 1
  const offset = query.offset || 0
  const entry = detail === 'withdrawals'
    ? { id: 'W1', amount_rub: 100, status: 'requested', created_at: '2026-12-08T10:00:00Z' }
    : detail === 'payments'
      ? { id: 'P1', name: 'Покупатель второго уровня', created_at: '2026-12-08T10:00:00Z', turnover_rub: 100, commission_rub: 7, percent: 7, level }
      : detail === 'repeats'
        ? { id: 'R1', name: 'Автор повтора', amount_rub: 5, credits_spent: 5, created_at: '2026-12-08T10:00:00Z' }
        : { id: offset ? '22' : '21', name: offset ? 'Реферал со второй страницы' : 'Реферал команды', username: 'test_ref', payments: 2, turnover_rub: 1234, commission_rub: 345 }
  return {
    timezone: 'Europe/Moscow', as_of: '2026-12-08', periods: { today: period, week: period, month: period, all: period },
    chart: Array.from({ length: 7 }, (_, index) => ({ day: '2026-12-0' + (index + 2), level1_rub: 30 + index, level2_rub: 7, repeat_rub: 5 })),
    team_counts: { level1: 12, level2: 3 }, available_rub: 245, balance_rub: 345, pending_rub: 100, withdrawn_rub: 0,
    recorded_turnover_rub: 1334, account_turnover_rub: 2000, ledger_totals_match: false,
    history_coverage: { status: 'incomplete', unmatched_direct_payments: 1, unmatched_direct_turnover_rub: 666, first_invoice_at: null, last_invoice_at: null, turnover_counter_delta_rub: 666, repeat_counter_delta_rub: 0 },
    minimum_withdrawal_rub: 500, detail, level, offset, next_offset: detail === 'team' && offset === 0 ? 20 : null, entries: [entry],
  }
}

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

const engine = process.env.PARTNER_BROWSER_ENGINE === 'webkit' ? 'webkit' : 'chromium'
const browser = await (engine === 'webkit' ? webkit : chromium).launch({ headless: true })
const screenshotDir = process.env.PARTNER_BROWSER_SCREENSHOTS
if (screenshotDir) await mkdir(screenshotDir, { recursive: true })
const page = await browser.newPage({ viewport: { width: 430, height: 900 } })

try {
  await page.addInitScript(() => {
    const initData = 'query_id=browser-test&user=%7B%22id%22%3A710099%2C%22first_name%22%3A%22Browser%22%7D&auth_date=1786200000&hash=test'
    window.__BANANO_TG_INIT_DATA__ = initData
    window.Telegram = {
      WebApp: {
        initData,
        initDataUnsafe: {},
        ready() {},
        expand() {},
      },
    }
    try {
      window.sessionStorage.setItem('__banano_tg_init_data', initData)
    } catch {}
  })

  await page.route('**/mini-app/api/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname

    if (path.endsWith('/api/bootstrap')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          telegram_id: 710099,
          first_name: 'Browser',
          last_name: 'Test',
          telegram_username: 'browser_test',
          photo_url: '',
          referral_code: 'BROWSERTEST',
          profile_link: '',
          referral_link: '',
          channel_url: '',
          prompt_repeat_balance_rub: 0,
          prompt_repeat_total_rub: 0,
          bot_username: 'example_bot',
          credits: 5,
          is_admin: false,
          mini_app_url: baseUrl,
          actions: [],
          payment_packages: [],
          image_models: [],
          video_models: [],
          recent_tasks: [],
          saved_references: [],
        }),
      })
      return
    }

    if (path.endsWith('/api/partner-overview')) {
      overviewCalls += 1
      lastQuery = JSON.parse(route.request().postData() || '{}')
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          is_partner: true,
          percent: firstLinePercent,
          level2_percent: secondLinePercent,
          level2_has_branch_overrides: hasBranchOverrides,
          referrals_count: 12,
          balance_rub: 345.5,
          prompt_repeat_balance_rub: 0,
          prompt_repeat_total_rub: 0,
          channel_url: '',
          referral_link: referralLink,
          status: partnerStatus,
          ...(expandedDashboard ? { dashboard: fixture(lastQuery) } : {}),
        }),
      })
      return
    }

    if (path.endsWith('/api/action')) {
      const body = JSON.parse(route.request().postData() || '{}')
      if (body.action === 'partner_apply') {
        applyCalls += 1
        partnerStatus = 'partner'
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ ok: true, status: 'approved', application_id: null, created: false }),
        })
        return
      }
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ ok: true }),
    })
  })

  await page.goto(baseUrl, { waitUntil: 'networkidle' })

  await page.getByRole('button', { name: /Сервисы/i }).click()
  await page.getByRole('button', { name: /Партнёрам/i }).click()

  await page.getByText('Ваш партнёрский кабинет', { exact: true }).waitFor()
  await page.getByText(expectedWebReferral, { exact: true }).waitFor()
  await page.getByRole('button', { name: /Скопировать ссылку/i }).waitFor()
  await page.getByText(/1 уровня: 30%/).waitFor()
  assert((await page.getByRole('button', { name: /Активировать ссылку|Подать заявку/i }).count()) === 0, 'Obsolete activation UI is still visible')

  for (const historicalStatus of ['pending', 'rejected', 'available']) {
    partnerStatus = historicalStatus
    await page.getByRole('button', { name: 'Обновить', exact: true }).click()
    await page.getByText(expectedWebReferral, { exact: true }).waitFor()
    await page.waitForFunction(() => !document.querySelector('button[disabled] .animate-spin'))
  }
  for (const assignedPercent of [40, 0]) {
    firstLinePercent = assignedPercent
    await page.getByRole('button', { name: 'Обновить', exact: true }).click()
    await page.getByText(new RegExp(`1 уровня: ${assignedPercent}%`)).waitFor()
  }
  await page.getByText(/2 уровня: 7%/).waitFor()
  secondLinePercent = 0
  hasBranchOverrides = true
  await page.getByRole('button', { name: 'Обновить', exact: true }).click()
  await page.getByText(/2 уровня: 0%/).waitFor()
  await page.getByText('Для отдельных реферальных веток действуют индивидуальные ставки.', { exact: true }).waitFor()
  assert((await page.getByText(referralLink, { exact: true }).count()) === 0, 'Legacy Telegram referral URL leaked into web cabinet')
  for (const width of [320, 390, 430]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `Partner cabinet overflows at ${width}px`)
  }
  expandedDashboard = true
  await page.getByRole('button', { name: 'Обновить', exact: true }).click()
  await page.getByText('Доступно к выводу', { exact: true }).waitFor()
  await page.getByText('Реферал команды', { exact: true }).waitFor()
  await page.getByText(/Покупок без подтверждённой записи/).waitFor()
  assert(lastQuery.dashboard === true, 'Expanded dashboard was not requested')
  assert(await page.getByRole('button', { name: 'Оформить вывод в Telegram' }).isDisabled(), 'Payout enabled below minimum')
  await page.getByRole('button', { name: 'Далее', exact: true }).click()
  await page.getByText('Реферал со второй страницы', { exact: true }).waitFor()
  assert(lastQuery.offset === 20, 'Pagination did not request the next page')
  await page.getByRole('button', { name: 'Покупки', exact: true }).click()
  await page.getByText('Покупатель второго уровня', { exact: true }).waitFor()
  await page.getByRole('button', { name: '2 линия', exact: true }).click()
  await page.getByRole('button', { name: '2 линия', exact: true, pressed: true }).waitFor()
  assert(lastQuery.level === 2, 'Second-line filter was not requested')
  await page.getByRole('button', { name: 'Выплаты', exact: true }).click()
  await page.getByText('Заявка #W1', { exact: true }).waitFor()
  for (const width of [320, 390, 430, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await page.evaluate(() => {
      const cabinet = document.querySelector('[data-slot="sheet-content"]')
      return cabinet && cabinet.scrollWidth <= cabinet.clientWidth + 2 && document.documentElement.scrollWidth <= window.innerWidth
    }), `Expanded cabinet overflows at ${width}px`)
    if (screenshotDir) {
      const cabinet = page.locator('[data-slot="sheet-content"]')
      await cabinet.locator('[class*="overflow-y-auto"]').first().evaluate(node => { node.scrollTop = 0 })
      await cabinet.screenshot({ path: screenshotDir + '/' + engine + '-' + width + '.png', animations: 'disabled' })
    }
  }
  // Exercise the new full-page navigation independently from the legacy sheet.
  await page.goto(baseUrl, { waitUntil: 'networkidle' })
  const bottomNav = page.getByRole('navigation', { name: 'Разделы приложения' })
  assert(await bottomNav.getByRole('button', { name: 'Motion', exact: true }).count() === 0, 'Motion slot was not replaced')
  await bottomNav.getByRole('button', { name: 'Партнёры', exact: true }).click()
  const full = page.getByRole('region', { name: 'Полноценный партнёрский кабинет' })
  await full.getByText('Мой доход', { exact: true }).waitFor()
  await full.getByText(expectedWebReferral, { exact: true }).waitFor()
  assert(lastQuery.period === 'today', 'Initial full cabinet period is not today')
  assert(await full.getByRole('button', { name: 'Вывести средства' }).isDisabled(), 'Payout enabled below configured minimum')
  const sectionNav = full.getByRole('navigation', { name: 'Разделы партнёрского кабинета' })
  await full.getByRole('button', { name: 'Неделя', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('[aria-label="Полноценный партнёрский кабинет"] [aria-busy="false"]') !== null)
  assert(lastQuery.period === 'week', 'Period selection did not load backend period')
  await sectionNav.getByRole('button', { name: 'Рефералы', exact: true }).click()
  await full.getByText('Реферал команды', { exact: true }).waitFor()
  await full.getByRole('button', { name: 'Покупки', exact: true }).click()
  await full.getByText('Покупатель второго уровня', { exact: true }).waitFor()
  await sectionNav.getByRole('button', { name: 'Повторы', exact: true }).click()
  await full.getByText('Автор повтора', { exact: true }).waitFor()
  assert(lastQuery.detail === 'repeats', 'Repeat history was not fetched')
  await sectionNav.getByRole('button', { name: 'Выплаты', exact: true }).click()
  await full.getByText('Заявка #W1', { exact: true }).waitFor()
  await sectionNav.getByRole('button', { name: 'Правила', exact: true }).click()
  await full.getByText('Правила программы', { exact: true }).waitFor()
  await sectionNav.getByRole('button', { name: 'Обзор', exact: true }).click()
  await full.getByText('Мой доход', { exact: true }).waitFor()
  for (const width of [320, 390, 430, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await full.evaluate(node => node.scrollWidth <= node.clientWidth + 2), 'Full cabinet overflow at ' + width)
    if (screenshotDir) await page.screenshot({path: screenshotDir + '/' + engine + '-full-' + width + '.png', fullPage: true, animations: 'disabled'})
  }
  await bottomNav.getByRole('button', { name: 'Сервисы', exact: true }).click()
  const motionService = page.getByRole('button', { name: /^Motion Control\b/ })
  await motionService.click()
  await page.getByRole('heading', { name: 'Перенос движения', exact: true }).waitFor()
  assert(applyCalls === 0, `Unexpected partner_apply calls: ${applyCalls}`)
  assert(overviewCalls >= 4, `Expected initial overview and refreshes, got ${overviewCalls}`)
  console.log(`open partner cabinet browser smoke: ok; overviewCalls=${overviewCalls}; applyCalls=${applyCalls}`)

} finally {
  await browser.close()
}
