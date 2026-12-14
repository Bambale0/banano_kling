import { mkdir } from 'node:fs/promises'
import { chromium, webkit } from 'playwright'

const baseUrl = process.env.PARTNER_BROWSER_URL || 'http://127.0.0.1:4173/mini-app/'
const referralLink = 'https://t.me/example_bot?startapp=ref_BROWSERTEST'
const expectedBotReferral = 'https://t.me/example_bot?start=ref_BROWSERTEST'
const expectedWebReferral = new URL('/login?web=1&ref=BROWSERTEST', baseUrl).toString()
let partnerStatus = 'partner'
let firstLinePercent = 30
let secondLinePercent = 7
let hasBranchOverrides = false
const supportContact = '@partner_fixture_support'
const supportDestination = 'https://t.me/partner_fixture_support'
const rateSupportCopy = 'Хотите увеличить процент? Напишите в поддержку. Каждую заявку рассматриваем индивидуально.'

let applyCalls = 0
let overviewCalls = 0
let expandedDashboard = false
let lastQuery = {}
const balance = { available_rub: 245.5, balance_rub: 345.5, pending_rub: 100, withdrawn_rub: 0 }
const recentLine1 = { payments: 1, turnover_rub: 568, commission_rub: 170.4 }
const line1 = { ...recentLine1, payments: 2, turnover_rub: 1234 }
const line2 = { payments: 1, turnover_rub: 100, commission_rub: 7 }
const recentPeriod = { level1: recentLine1, level2: { payments: 0, turnover_rub: 0, commission_rub: 0 }, turnover_rub: 568, commission_rub: 170.4, repeat_rub: 5, income_rub: 175.4, purchase_count: 1, repeat_count: 1 }
const allTime = { ...recentPeriod, level1: line1, level2: line2, turnover_rub: 1334, commission_rub: 177.4, repeat_rub: 12, repeat_count: 2, income_rub: 189.4, purchase_count: 3 }
const recentPurchase = { id: 'P1', name: 'Покупатель первой линии', created_at: '2026-12-08T10:00:00Z', invoice_at: '2026-12-08T09:00:00Z', turnover_rub: 568, commission_rub: 170.4, percent: 30, commission_recorded: true, level: 1 }
const unrecordedPurchase = { id: 'P2', name: 'Исторический покупатель первой линии', created_at: '2026-09-08T10:00:00Z', invoice_at: '2026-09-08T10:00:00Z', turnover_rub: 666, commission_rub: null, percent: null, commission_recorded: false, level: 1 }
const secondLinePurchase = { id: 'P3', name: 'Покупатель второго уровня', created_at: '2026-10-08T10:00:00Z', turnover_rub: 100, commission_rub: 7, percent: 7, commission_recorded: true, level: 2 }
const money = amount => new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB' }).format(amount)

function fixture(query) {
  const detail = query.detail || 'team'
  const level = query.level || 1
  const offset = query.offset || 0
  const entry = detail === 'withdrawals'
    ? { id: 'W1', amount_rub: 100, status: 'requested', created_at: '2026-12-08T10:00:00Z' }
    : detail === 'payments'
      ? null
      : detail === 'repeats'
        ? { id: 'R1', name: 'Скрытый пользователь', username: 'test_repeat_actor', amount_rub: 5, credits_spent: 7.25, source_type: 'feed', created_at: '2026-12-08T10:00:00Z' }
        : { id: offset ? '22' : level === 2 ? '23' : '21', name: offset ? 'Реферал со второй страницы' : level === 2 ? 'Реферал второй линии' : 'Реферал команды', username: 'test_ref', ...(level === 2 ? line2 : { ...line1, unrecorded_payments: 1 }) }
  const allHistory = !query.period || query.period === 'all'
  let entries = [entry]
  if (detail === 'repeats' && allHistory) entries.push({ id: 'R2', amount_rub: 7, credits_spent: null, source_type: null })
  if (detail === 'withdrawals') entries.push({
    id: 'W2', amount_rub: 10, status: 'completed', created_at: '2026-12-02T10:00:00Z', updated_at: '2026-12-05T12:00:00Z',
  })
  if (detail === 'payments') {
    entries = level === 1 ? [recentPurchase] : []
    if (allHistory) entries.push(level === 1 ? unrecordedPurchase : secondLinePurchase)
  }
  return {
    timezone: 'Europe/Moscow', as_of: '2026-12-08', periods: { today: recentPeriod, week: recentPeriod, month: recentPeriod, all: allTime },
    chart: Array.from({ length: 7 }, (_, index) => ({ day: '2026-12-0' + (index + 2), level1_rub: 30 + index, level2_rub: 7, repeat_rub: 5 })),
    team_counts: { level1: 12, level2: 3 }, ...balance,
    recorded_turnover_rub: 668, account_turnover_rub: 1334, ledger_totals_match: false,
    history_coverage: { status: 'incomplete', unmatched_direct_payments: 1, unmatched_direct_turnover_rub: 666, first_invoice_at: null, last_invoice_at: null, turnover_counter_delta_rub: 666, repeat_counter_delta_rub: 0 },
    minimum_withdrawal_rub: 500, detail, level, offset, next_offset: detail === 'team' && offset === 0 ? 20 : null, entries,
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
    window.__fixtureCopied = []
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
      writeText: async url => { window.__fixtureCopied.push(url) },
    } })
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
          support_contact: supportContact,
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
          balance_rub: balance.balance_rub,
          prompt_repeat_balance_rub: 0,
          prompt_repeat_total_rub: 0,
          channel_url: '',
          referral_link: referralLink,
          referral_bot_link: expectedBotReferral,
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
  await page.getByText(expectedBotReferral, { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Скопировать веб-ссылку', exact: true }).click()
  await page.getByRole('button', { name: 'Скопировать ссылку бота', exact: true }).click()
  await page.waitForFunction(([web, bot]) => JSON.stringify(window.__fixtureCopied) === JSON.stringify([web, bot]), [expectedWebReferral, expectedBotReferral])
  await page.getByText(/1 уровня: 30%/).waitFor()
  const compactSupport = page.getByRole('link', { name: 'поддержку', exact: true })
  await compactSupport.waitFor()
  assert(await compactSupport.getAttribute('href') === supportDestination, 'Compact conditions did not use configured support contact')
  assert((await compactSupport.locator('..').innerText()).trim() === rateSupportCopy, 'Missing / changed compact support copy')
  assert(await compactSupport.count() === 1, 'Duplicate support link in compact conditions')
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
  assert((await page.getByText(referralLink, { exact: true }).count()) === 0, 'Mini App launch URL should not be displayed as a bot referral')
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
  const compactPurchase = page.getByText(recentPurchase.name, { exact: true }).locator('../..')
  await compactPurchase.getByText(/Счёт выставлен: .*12:00 МСК/).waitFor()
  await compactPurchase.getByText(/Дата начисления комиссии: .*13:00 МСК/).waitFor()
  await page.getByRole('button', { name: '2 линия', exact: true }).click()
  await page.getByText(secondLinePurchase.name, { exact: true }).waitFor()
  assert(lastQuery.level === 2, 'Second-line filter was not requested')
  await page.getByRole('button', { name: 'Повторы', exact: true }).click()
  await page.getByText('Расход за повтор: 7,25 🍌', { exact: true }).waitFor()
  await page.getByText('Источник повтора: Публикация из ленты', { exact: true }).waitFor()
  assert(lastQuery.detail === 'repeats', 'Compact cabinet did not request repeat details')
  assert((await page.getByRole('button', { name: '2 линия', exact: true }).count()) === 0, 'Repeats must not imply a line filter')
  await page.getByRole('button', { name: 'Выплаты', exact: true }).click()
  await page.getByText('Заявка #W1', { exact: true }).waitFor()
  const compactCompleted = page.getByText('Заявка #W2', { exact: true }).locator('../..')
  await compactCompleted.getByText('Статус: Отмечено выплаченным', { exact: true }).waitFor()
  await compactCompleted.getByText('Фактическая дата выплаты: нет данных', { exact: true }).waitFor()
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
  await full.getByText(expectedBotReferral, { exact: true }).waitFor()
  await full.getByRole('button', { name: 'Скопировать ссылку бота', exact: true }).click()
  await full.getByRole('button', { name: 'Скопировать веб-ссылку', exact: true }).click()
  await page.waitForFunction(([bot, web]) => JSON.stringify(window.__fixtureCopied) === JSON.stringify([bot, web]), [expectedBotReferral, expectedWebReferral])
  const periodButton = (name, pressed) => full.getByRole('button', { name, exact: true, pressed })
  const balanceCard = full.getByRole('heading', { name: 'Мой баланс', exact: true }).locator('..')
  await periodButton('Всё время', true).waitFor()
  assert(lastQuery.period === 'all', 'Initial full cabinet request did not cover all history')
  const incomeCard = full.getByText('Доход по начислениям', { exact: true }).locator('../..')
  await incomeCard.getByText(money(allTime.income_rub), { exact: true }).waitFor()
  for (const [label, totals] of [['Первая линия', line1], ['Вторая линия', line2]]) {
    const lineCard = full.getByRole('heading', { name: label, exact: true }).locator('..')
    await lineCard.getByText(money(totals.turnover_rub), { exact: true }).waitFor()
    await lineCard.getByText(money(totals.commission_rub), { exact: true }).waitFor()
  }
  await balanceCard.getByText(money(balance.available_rub), { exact: true }).waitFor()
  assert(await full.getByRole('button', { name: 'Вывести средства' }).isDisabled(), 'Payout enabled below configured minimum')
  const sectionNav = full.getByRole('navigation', { name: 'Разделы партнёрского кабинета' })
  await periodButton('Неделя').click()
  await periodButton('Неделя', true).waitFor()
  await full.locator('[aria-busy="false"]').waitFor()
  assert(lastQuery.period === 'week', 'Period selection did not load backend period')
  await incomeCard.getByText(money(recentPeriod.income_rub), { exact: true }).waitFor()
  await balanceCard.getByText(money(balance.available_rub), { exact: true }).waitFor()
  await sectionNav.getByRole('button', { name: 'Рефералы', exact: true }).click()
  await full.getByText('Реферал команды', { exact: true }).waitFor()
  await full.getByRole('button', { name: '2 линия', exact: true }).click()
  await full.getByText('Реферал второй линии', { exact: true }).waitFor()
  assert(lastQuery.detail === 'team' && lastQuery.level === 2, 'Second-line referrals were not fetched')
  await full.getByRole('button', { name: '1 линия', exact: true }).click()
  await full.getByText('Реферал команды', { exact: true }).waitFor()
  await full.getByRole('button', { name: 'Покупки', exact: true }).click()
  await full.getByText(recentPurchase.name, { exact: true }).waitFor()
  assert(lastQuery.detail === 'payments' && lastQuery.period === 'week' && lastQuery.level === 1, 'First-line purchases did not retain the selected week')
  const historicalName = full.getByText(unrecordedPurchase.name, { exact: true })
  assert(await historicalName.count() === 0, 'An old purchase appeared in the weekly history')
  await periodButton('Всё время').click()
  await historicalName.waitFor()
  assert(lastQuery.detail === 'payments' && lastQuery.period === 'all', 'All-time purchase history was not fetched')
  const historicalRow = historicalName.locator('../..')
  await historicalRow.getByText(money(unrecordedPurchase.turnover_rub), { exact: true }).waitFor()
  await historicalRow.getByText('Историческая покупка: комиссия не зафиксирована', { exact: true }).waitFor()
  await historicalRow.getByText('Нет записи комиссии', { exact: true }).waitFor()
  await historicalRow.getByText(/Счёт выставлен: .*13:00 МСК/).waitFor()
  assert((await historicalRow.getByText(/Дата начисления комиссии/).count()) === 0, 'Unrecorded purchase showed a fabricated commission date')
  assert(!/начислено:|ставка:|\b(?:null|0)%/i.test(await historicalRow.innerText()), 'Historical purchase showed a fabricated commission or rate')
  await full.getByRole('button', { name: '2 линия', exact: true }).click()
  const secondLineRow = full.getByText(secondLinePurchase.name, { exact: true }).locator('../..')
  await secondLineRow.getByText('Ставка: 7%', { exact: true }).waitFor()
  await secondLineRow.getByText(`Начислено: ${money(secondLinePurchase.commission_rub)}`, { exact: true }).waitFor()
  assert(lastQuery.detail === 'payments' && lastQuery.period === 'all' && lastQuery.level === 2, 'Second-line historical purchases were not fetched')
  assert(await historicalName.count() === 0, 'First-line purchase appeared under the second line')
  await sectionNav.getByRole('button', { name: 'Повторы', exact: true }).click()
  const storedRepeat = full.getByText('Расход за повтор: 7,25 🍌', { exact: true }).locator('../../..')
  await storedRepeat.getByText('Начислено вам', { exact: true }).waitFor()
  await storedRepeat.getByText(money(5), { exact: true }).waitFor()
  await full.getByText('Расход за повтор: нет данных', { exact: true }).waitFor()
  await full.getByText('Источник повтора: нет данных', { exact: true }).waitFor()
  assert((await full.getByText(/Скрытый пользователь|test_repeat_actor/).count()) === 0, 'Unneeded repeater identity was displayed')
  assert(lastQuery.detail === 'repeats', 'Repeat history was not fetched')
  for (const width of [320, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await full.evaluate(node => node.scrollWidth <= node.clientWidth + 2), 'Repeat details overflow at ' + width)
  }
  await sectionNav.getByRole('button', { name: 'Выплаты', exact: true }).click()
  await full.getByText('Заявка #W1', { exact: true }).waitFor()
  const completedPayout = full.getByText('Заявка #W2', { exact: true }).locator('../..')
  await completedPayout.getByText(/Дата заявки: .*13:00 МСК/).waitFor()
  await completedPayout.getByText(/Обновление записи: .*15:00 МСК/).waitFor()
  await completedPayout.getByText('Фактическая дата выплаты: нет данных', { exact: true }).waitFor()
  await balanceCard.getByText(money(balance.available_rub), { exact: true }).waitFor()
  await sectionNav.getByRole('button', { name: 'Правила', exact: true }).click()
  await full.getByText('Правила программы', { exact: true }).waitFor()
  await sectionNav.getByRole('button', { name: 'Обзор', exact: true }).click()
  await full.getByText('Мой доход', { exact: true }).waitFor()
  const conditions = full.getByRole('heading', { name: 'Мои условия', exact: true }).locator('..')
  const fullSupport = conditions.getByRole('link', { name: 'поддержку', exact: true })
  for (const width of [320, 390, 430, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await fullSupport.isVisible(), 'Support CTA was not visible at ' + width)
    assert(await fullSupport.getAttribute('href') === supportDestination, 'Full cabinet did not use configured support')
    assert((await fullSupport.locator('..').innerText()).trim() === rateSupportCopy, 'Missing / changed full support copy')
    assert(await fullSupport.count() === 1, 'Duplicate support link in full conditions')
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
