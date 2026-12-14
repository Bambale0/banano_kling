// Isolated public buyer flow. No real Telegram, provider, user or wallet writes.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { chromium, devices } from 'playwright'

const base = 'http://127.0.0.1:4381'
const server = spawn('python3', ['-m', 'http.server', '4381', '--bind', '127.0.0.1',
  '--directory', '.e2e-server'], { stdio: 'ignore' })
let browser
let starts = 0
let startKey
const jobId = 'a'.repeat(32)
try {
  for (let i = 0; i < 50; i++) {
    try { if ((await fetch(base + '/mini-app/')).ok) break } catch {}
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({ ...devices['iPhone 13'] })
  const page = await context.newPage()
  page.setDefaultTimeout(20000)
  await context.addInitScript(() => {
    window.Telegram = { WebApp: { initData: 'query_id=synthetic-paid-astro', initDataUnsafe: {},
      ready() {}, expand() {}, onEvent() {}, offEvent() {}, openTelegramLink() {}, platform: 'ios' } }
  })
  await context.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/telegram-web-app.js'))
      return route.fulfill({ contentType: 'application/javascript', body: '// fixture' })
    if (url.pathname.includes('/mini-app/api/')) {
      let body = { ok: true }
      let status = 200
      if (url.pathname.endsWith('/bootstrap')) body = { ok: true, telegram_id: 424242,
        first_name: 'QA', credits: 220, is_admin: false, astro_facts_enabled: true,
        telegram_chat_available: true, telegram_bot_start_required: false,
        bot_username: 'qa_bot', mini_app_url: base + '/mini-app/',
        image_models: [], video_models: [], recent_tasks: [], saved_references: [], actions: [], payment_packages: [] }
      else if (url.pathname.endsWith('/reports/prices')) body = { ok: true,
        prices: { natal: 42.5, compatibility: 52, karma: 53, year: 54, month: 35, solar: 56, lunar: null },
        billing_enabled: true }
      else if (url.pathname.endsWith('/astro/places')) body = { ok: true, results: [{
        place_id: 498817, name: 'Санкт-Петербург', country_code: 'RU', timezone: 'Europe/Moscow',
        latitude: 59.9, longitude: 30.3 }] }
      else if (url.pathname.endsWith('/reports/start')) {
        starts++
        const request = route.request().postDataJSON()
        assert.equal(request.purchase_consent, true)
        assert.equal(request.consent, true)
        assert.equal(request.price_cents, 4250)
        assert.match(request.request_id, /^[a-f0-9]{32}$/)
        assert.deepEqual(request.input, { date: '29.02.2000', time: '13:45', place_id: 498817 })
        if (starts === 1) {
          startKey = request.request_id
          status = 503
          body = { ok: false, error: 'engine_unavailable' }
        } else {
          assert.equal(request.request_id, startKey)
          status = 202
          body = { ok: true, job_id: jobId, status: 'queued', payment_state: 'reserved' }
        }
      } else if (url.pathname.endsWith('/reports/status')) body = { ok: true, status: 'failed',
        payment_state: 'refunded', retry_available: false }
      else if (url.pathname.endsWith('/reports/history')) body = { ok: true,
        jobs: [{ job_id: jobId, service_id: 'natal', status: 'failed', created_at: 1794931200, payment_state: 'refunded' }] }
      else if (url.pathname.endsWith('/trends/catalog')) body = { ok: true, categories: [] }
      else if (url.pathname.endsWith('/feed')) body = { ok: true, feed: [], models: [] }
      else if (url.pathname.endsWith('/genjutsu')) body = { ok: true, items: [], visible: false }
      return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    }
    return url.origin === base ? route.continue() : route.abort()
  })
  await page.goto(base + '/mini-app/?tgWebAppData=query_id%3Dsynthetic-paid-astro', { waitUntil: 'networkidle' })
  await page.getByRole('button', { name: 'Астро', exact: true }).click()
  await page.getByRole('button', { name: 'Натальная карта 42,5 🍌', exact: true }).click()
  const panel = page.getByLabel('Полный персональный ИИ-разбор')
  const create = panel.getByRole('button', { name: /Купить полный ИИ-разбор/ })
  await create.waitFor()
  assert.equal(await create.isDisabled(), true)
  assert.equal(starts, 0)
  await page.getByLabel('person: дата рождения', { exact: true }).fill('29.02.2000')
  await page.getByLabel('person: время рождения', { exact: true }).fill('13:45')
  await page.getByRole('combobox', { name: 'person: место рождения' }).fill('Санкт')
  await page.getByRole('option', { name: /Выбрать Санкт-Петербург/ }).click()
  await panel.getByRole('checkbox').check()
  await create.click()
  await panel.getByText(/Не удалось подтвердить заказ/).waitFor()
  await create.click()
  await panel.getByText(/Бананы возвращены на баланс/).waitFor()
  assert.equal(starts, 2)
  await panel.getByRole('button', { name: 'Мои предыдущие отчёты' }).click()
  await panel.getByRole('button', { name: 'Открыть', exact: true }).click()
  assert.equal(starts, 2)
  assert.equal(await panel.getByRole('button', { name: 'Повторить отчёт', exact: true }).count(), 0)
  console.log('ASTRO_PUBLIC_PAID_BROWSER_OK')
} finally {
  await browser?.close()
  server.kill()
}
