import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { chromium } from 'playwright'

// Browser contract test: every API, upload, import and provider request is mocked.
// Only this task-owned static server is reachable. No paid work or user data.
const port = Number(process.env.WAN3_E2E_PORT || 4196)
const origin = `http://127.0.0.1:${port}`, base = origin + '/mini-app/'
const root = mkdtempSync(join(tmpdir(), 'wan3-prime-browser-'))
symlinkSync(resolve('out'), join(root, 'mini-app'), 'dir')
const server = spawn('python3', ['-m', 'http.server', String(port), '--bind', '127.0.0.1', '--directory', root], { stdio: 'ignore' })
const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a++sAAAAASUVORK5CYII=', 'base64')
const video = readFileSync(new URL('./fixtures/seedance25-source.mp4', import.meta.url))
const wan = { id: 'wan_3_prime', label: 'Wan 3.0 Video Prime', description: 'All Wan modes',
  durations: [-1, ...Array.from({ length: 29 }, (_, i) => i + 2)], ratios: ['adaptive', '16:9', '4:3', '1:1', '3:4', '9:16'],
  supports: ['text', 'imgtxt', 'first_last', 'video', 'edit', 'file', 'link'], costs: {},
  quality_costs: { '480p': 1, '720p': 2, '1080p': 3 }, wan_resolutions: ['480P', '720P', '1080P'], requires_quality_pricing: true }
const extraModels = Array.from({ length: 17 }, (_, i) => ({ ...wan, id: `other_model_${i}`, label: `Other Model ${i}`, description: 'Synthetic model', supports: ['text'], costs: { '5': 5 } }))
const bootstrap = { ok: true, telegram_id: 424242, first_name: 'Synthetic', last_name: 'Wan QA', telegram_username: 'wan_qa', photo_url: '',
  referral_code: 'TEST', profile_link: '', referral_link: '', channel_url: '', prompt_repeat_balance_rub: 0, prompt_repeat_total_rub: 0,
  bot_username: 'synthetic_bot', credits: 1000, is_admin: false, telegram_chat_available: true, mini_app_url: base, actions: [], payment_packages: [],
  image_models: [{ id: 'banana_pro', label: 'Synthetic image model', ratios: ['1:1'], max_references: 8, cost: 2 }],
  video_models: [wan, ...extraModels], recent_tasks: [], saved_references: [] }
let browser
async function setup(width = 375, behavior = {}) {
  const context = await browser.newContext({ viewport: { width, height: 840 }, ...(behavior.expiringPicker ? { userAgent: 'Mozilla/5.0 (Linux; Android 15; Samsung) Telegram-Android' } : {}) })
  const page = await context.newPage(); page.setDefaultTimeout(12000)
  const errors = [], quotes = [], generations = [], uploads = new Map(), completedUploads = new Set(), chunks = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(() => {
    window.Telegram = { WebApp: { initData: 'query_id=wan3-browser-fixture', initDataUnsafe: {}, ready() {}, expand() {}, onEvent() {}, offEvent() {} } }
  })
  if (behavior.expiringPicker) await page.addInitScript(() => {
    const originals = [], expired = new WeakSet()
    document.addEventListener('change', event => {
      if (event.target instanceof HTMLInputElement && event.target.type === 'file') {
        originals.push(...Array.from(event.target.files || []))
      }
    }, true)
    const slice = File.prototype.slice
    File.prototype.slice = function (...args) {
      if (expired.has(this)) throw new DOMException('Picked content URI expired after await', 'NotReadableError')
      return slice.apply(this, args)
    }
    const fetch = window.fetch.bind(window)
    window.fetch = (input, init) => {
      if (String(input).endsWith('/wan3/upload/init')) originals.forEach(file => expired.add(file))
      return fetch(input, init)
    }
  })
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url())
    if (url.pathname.endsWith('/telegram-web-app.js')) return route.fulfill({ contentType: 'application/javascript', body: '// synthetic fixture' })
    if (url.hostname === 'owned.test') return route.fulfill({ contentType: 'image/png', body: image })
    if (url.pathname.includes('/mini-app/api/')) {
      const body = req.headers()['content-type']?.includes('application/json') ? req.postDataJSON() : {}
      let result = { ok: true }, status = 200
      if (url.pathname.endsWith('/bootstrap')) result = behavior.lowBalance
        ? { ...bootstrap, credits: 15.5, payment_packages: [{ id: 'test-pack', name: 'Пакет', credits: 100, price_rub: 100, price_stars: 100 }] }
        : behavior.ordinary ? { ...bootstrap, video_models: [{ ...wan, id: 'wan_3', label: 'Wan 3.0 Video' }, ...extraModels] } : bootstrap
      else if (url.pathname.endsWith('/genjutsu')) result = body.action === 'recipe_list' ? { ok: true, items: [] } : { ok: true, visible: false }
      else if (url.pathname.endsWith('/feed')) result = { ok: true, feed: [] }
      else if (behavior.happyTrend && url.pathname.endsWith('/prompts/detail')) {
        assert.equal(body.prompt_id, 731)
        result = { ok: true, prompt: { id: 731, title: 'Синтетический HappyWan', description: 'QA',
          model: null, prompt_text: '', category: 'video', tags: ['trend', 'trend-video'], status: 'approved',
          generation_settings: { kind: 'video', happywan_recipe: true, wan3_recipe_version: 1 } } }
      } else if (behavior.happyTrend && url.pathname.endsWith('/wan3/repeat-plan')) {
        assert.equal(body.trend_id, 731)
        result = { ok: true, trend_id: 731, repeat_plan_hash: 'happy-fixture',
          recipe: { model: 'happywan', scenario: 'reference', prompt: '', duration: 35, resolution: '1080P',
            aspect_ratio: '21:9', audio: false, output_format: 'mp4', return_last_frame: false },
          slots: [
            { key: 'image:0', kind: 'image', role: 'reference', index: 0, binding: 'fixed' },
            { key: 'video:0', kind: 'video', role: 'reference', index: 0, binding: 'upload' },
          ] }
      } else if (url.pathname.endsWith('/prompts')) result = { ok: true, prompts: [] }
      else if (url.pathname.endsWith('/wan3/upload/init')) {
        const id = body.upload_id; assert.match(id, /^[a-f0-9]{32}$/); uploads.set(id, body)
        result = { ok: true, upload_id: id, chunk_size: 7 * 1024 * 1024 }
      } else if (url.pathname.endsWith('/wan3/upload/chunk')) {
        if (behavior.expiringPicker) assert.deepEqual(Buffer.from(body.chunk_base64, 'base64'), image, 'Exact photo bytes survive native handle expiry')
        chunks.push(true)
      }
      else if (url.pathname.endsWith('/wan3/upload/complete')) {
        const upload = uploads.get(body.upload_id); assert.ok(upload, 'Unknown upload session')
        completedUploads.add(body.upload_id)
        result = { ok: true, kind: upload.kind, url: `https://owned.test/${upload.filename}`, filename: upload.filename, size: upload.size }
      } else if (url.pathname.endsWith('/wan3/upload/cancel')) {
        result = { ok: true, status: completedUploads.has(body.upload_id) ? 'completed' : 'cancelled' }
      } else if (url.pathname.endsWith('/wan3/import')) result = { ok: true, kind: body.kind, url: body.url, filename: 'page' }
      else if (url.pathname.endsWith('/wan3/quote')) {
        assert.equal(generations.length, 0, 'Quote is tested before any launch')
        quotes.push(body)
        const source = (body.recipe.reference_video_urls || []).length * 2.5
        const billed = body.recipe.duration === -1 ? 30 : source + body.recipe.duration
        result = { ok: true, quote_hash: 'synthetic-quote', reserve_cost: billed * 2, billing_duration_seconds: billed,
          source_video_duration_seconds: source, tariff_missing: false, admin_free: false, auto_duration: body.recipe.duration === -1 }
      } else if (url.pathname.endsWith('/wan3/generate')) {
        generations.push(body)
        if (behavior.unknownOnce && generations.length === 1) result = { ok: true, status: 'unknown', internal_task_id: 'wan3_browser_unknown', reserve_cost: 60 }
        else result = { ok: true, status: 'queued', internal_task_id: 'wan3_browser_task', reserve_cost: 60, credits: 940 }
      } else if (/generate|repeat|remix|payment|upload|wan3/.test(url.pathname)) throw new Error(`Unexpected mutation or unimplemented route: ${url.pathname}`)
      return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(result) })
    }
    if (url.origin === origin) return route.continue()
    return route.abort()
  })
  await page.goto(base + '?tgWebAppData=query_id%3Dwan3-e2e' + (behavior.happyTrend ? '&startapp=prompt_731' : ''), { waitUntil: 'networkidle' })
  if (behavior.happyTrend) await page.getByTestId('happywan-form').waitFor()
  else {
    await page.getByRole('button', { name: 'Видео', exact: true }).click()
    await page.getByTestId('wan3-prime-form').waitFor()
  }
  return { page, context, errors, quotes, generations, uploads, chunks }
}
async function upload(page, label, name, kind = 'image/png', buffer = image) {
  await page.getByLabel(label, { exact: true }).setInputFiles({ name, mimeType: kind, buffer })
  await page.getByText(name, { exact: true }).waitFor()
}
const cases = [
  ['text', 'По тексту'], ['first_frame', 'Первый кадр'], ['first_last', 'Первый и последний кадры'],
  ['reference', 'По референсам'], ['edit', 'Редактирование видео'], ['file', 'Из документа'], ['link', 'Из веб-страницы'],
]
try {
  const deadline = Date.now() + 20000
  while (true) {
    if (server.exitCode !== null) throw new Error('Task-owned browser server did not start')
    try { if ((await fetch(base)).ok) break } catch {}
    if (Date.now() > deadline) throw new Error('Static export not ready')
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  browser = await chromium.launch({ headless: true, executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH || undefined })
  for (const ordinary of [false, true]) {
  for (const [mode, label] of cases) {
    const qa = await setup(mode === 'edit' ? 320 : 375, { ordinary }), { page } = qa
    await page.getByRole('button', { name: label, exact: true }).click()
    if (mode === 'text' || mode === 'edit') await page.getByLabel('Инструкции Wan').fill('Изменить одежду по Image1; сохранить движение Video1.'.replace(mode === 'text' ? /по Image1; сохранить движение Video1/ : /UNUSED/, 'в кадре'))
    if (mode === 'first_frame' || mode === 'first_last') await upload(page, 'Загрузить первый кадр', 'first.png')
    if (mode === 'first_last') await upload(page, 'Загрузить последний кадр', 'last.png')
    if (mode === 'edit') {
      await upload(page, 'Загрузить исходное видео', 'source.mp4', 'video/mp4', video)
      await upload(page, 'Загрузить фото-референсы', 'person.png')
      await upload(page, 'Загрузить видео-референсы', 'style.mp4', 'video/mp4', video)
      await upload(page, 'Загрузить аудио-референсы', 'sound.mp3', 'audio/mpeg', Buffer.from('synthetic audio'))
      await page.getByLabel('Дополнительный источник').selectOption('file')
      await upload(page, 'Загрузить документ', 'brief.pdf', 'application/pdf', Buffer.from('%PDF synthetic browser fixture'))
    }
    if (mode === 'reference') await upload(page, 'Загрузить аудио-референсы', 'audio-only.mp3', 'audio/mpeg', Buffer.from('synthetic audio'))
    if (mode === 'file') {
      await upload(page, 'Загрузить документ', 'script.md', 'text/markdown', Buffer.from('# Synthetic script'))
      await upload(page, 'Загрузить фото-референсы', 'product.png')
    }
    if (mode === 'link') {
      await page.getByText('Добавить адрес страницы', { exact: true }).click()
      await page.getByLabel('Ссылка: Веб-страница').fill('https://example.com/public-brief')
      await page.getByRole('button', { name: 'Добавить', exact: true }).last().click()
      await page.getByText('page', { exact: true }).waitFor()
      await upload(page, 'Загрузить видео-референсы', 'reference.mp4', 'video/mp4', video)
    }
    await page.getByLabel('Качество Wan').selectOption('720P')
    await page.getByLabel('Формат Wan').selectOption('9:16')
    const duration = page.getByRole('slider', { name: 'Длительность Wan', exact: true })
    const autoDuration = page.getByRole('switch', { name: 'Auto: длительность Wan', exact: true })
    assert.equal(await duration.inputValue(), '5')
    assert.equal(await duration.getAttribute('min'), '2')
    assert.equal(await duration.getAttribute('max'), '30')
    assert.equal(await duration.getAttribute('step'), '1')
    await duration.press('Home')
    assert.equal(await duration.inputValue(), '2')
    for (let step = 0; step < 5; step += 1) await duration.press('ArrowRight')
    assert.equal(await duration.getAttribute('aria-valuetext'), '7 секунд')
    await page.getByText('7 сек', { exact: true }).waitFor()
    await autoDuration.check()
    assert.equal(await autoDuration.isChecked(), true)
    assert.equal(await duration.isDisabled(), true)
    await autoDuration.uncheck()
    assert.equal(await duration.isEnabled(), true)
    assert.equal(await duration.inputValue(), '7', 'Leaving Auto restores manual seconds')
    if (mode === 'edit') await autoDuration.check()
    await page.getByLabel('Вариант результата Wan').fill('0')
    await page.getByLabel('Аудио в результате').uncheck()
    await page.getByLabel('Проверка контента').check()
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1), false, 'Overflow in ' + mode)
    await page.getByRole('button', { name: 'Рассчитать стоимость', exact: true }).click()
    const start = page.getByRole('button', { name: 'Запустить Wan', exact: true })
    // Quote completion inserts the price/notice block above Start. Scrolling
    // before that render can put the button under the persistent navigation.
    await page.waitForFunction(() => Array.from(document.querySelectorAll('button')).some(button => button.textContent.trim() === 'Запустить Wan' && !button.disabled))
    await start.evaluate(el => el.scrollIntoView({ block: 'center', behavior: 'instant' }))
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    assert.equal(await start.evaluate(el => { const r = el.getBoundingClientRect(); return el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)) }), true, 'Start obscured by navigation')
    if (mode === 'edit') {
      mkdirSync('.artifacts/wan3-prime', { recursive: true })
      await page.getByTestId('wan3-prime-form').screenshot({ path: '.artifacts/wan3-prime/editor-320.png' })
    }
    await start.click()
    await page.getByText('wan3_browser_task', { exact: true }).waitFor()
    assert.equal(qa.generations.length, 1)
    const sent = qa.generations[0]
    assert.equal(sent.recipe.model, ordinary ? 'wan_3' : 'wan_3_prime')
    assert.equal(sent.quote_hash, 'synthetic-quote'); assert.ok(sent.idempotency_key)
    assert.equal(sent.recipe.scenario, mode); assert.equal(sent.recipe.seed, 0); assert.equal(sent.recipe.audio, false)
    assert.equal(sent.recipe.nsfw_checker, true); assert.equal(sent.recipe.resolution, '720P'); assert.equal(sent.recipe.aspect_ratio, '9:16')
    assert.equal(sent.recipe.duration, mode === 'edit' ? -1 : 7)
    assert.deepEqual(sent.recipe, qa.quotes.at(-1).recipe)
    if (mode === 'edit') {
      assert.deepEqual(sent.recipe.reference_video_urls, ['https://owned.test/source.mp4', 'https://owned.test/style.mp4'])
      assert.deepEqual(sent.recipe.reference_file_urls, ['https://owned.test/brief.pdf'])
      assert.equal(sent.recipe.first_frame_url, null); assert.equal(sent.recipe.last_frame_url, null)
    }
    assert.deepEqual(qa.errors, [])
    await qa.context.close()
    console.log(`PASS browser Wan ${ordinary ? "ordinary" : "Prime"} ${mode}: all output fields, owned uploads/import, quote then explicit launch`)
  }
  }
  const filter = await setup(430)
  await filter.page.locator('[data-testid="wan3-prime-form"] button[aria-expanded]').click()
  const menu = filter.page.getByTestId('model-select-menu')
  await menu.getByRole('button', { name: 'Другое', exact: true }).click()
  assert.equal(await menu.getByRole('button', { name: /Other Model/ }).count(), 8)
  await menu.getByRole('button', { name: 'Дальше', exact: true }).click()
  assert.equal(await menu.getByRole('button', { name: /Other Model/ }).count(), 8)
  await menu.getByLabel('Поиск модели').fill('Other Model 16')
  assert.equal(await menu.getByRole('button', { name: /Other Model/ }).count(), 1)
  await menu.getByLabel('Поиск модели').fill('')
  await menu.getByRole('button', { name: 'Wan', exact: true }).click()
  await menu.getByRole('button', { name: /Wan 3.0 Video Prime/ }).click()
  assert.deepEqual(filter.errors, [])
  await filter.context.close()
  console.log('PASS browser model family filtering, search, pagination and selected-model return')
  const retry = await setup(375, { unknownOnce: true })
  await retry.page.getByLabel('Инструкции Wan').fill('Синтетический рассвет.')
  await retry.page.getByRole('button', { name: 'Рассчитать стоимость', exact: true }).click()
  await retry.page.getByRole('button', { name: 'Запустить Wan', exact: true }).click()
  await retry.page.getByText('wan3_browser_unknown', { exact: true }).waitFor()
  assert.equal(await retry.page.getByLabel('Инструкции Wan').isDisabled(), true)
  assert.equal(await retry.page.getByRole('slider', { name: 'Длительность Wan', exact: true }).isDisabled(), true)
  assert.equal(await retry.page.getByRole('switch', { name: 'Auto: длительность Wan', exact: true }).isDisabled(), true)
  await retry.page.getByRole('button', { name: 'Проверить запуск', exact: true }).click()
  await retry.page.getByText('wan3_browser_task', { exact: true }).waitFor()
  assert.equal(retry.generations.length, 2)
  assert.equal(retry.generations[0].idempotency_key, retry.generations[1].idempotency_key)
  assert.deepEqual(retry.errors, [])
  await retry.context.close()
  console.log('PASS browser unknown acknowledgement preserves composer and idempotency key')
  const picker = await setup(375, { expiringPicker: true })
  await picker.page.getByRole('button', { name: 'По референсам', exact: true }).click()
  await picker.page.getByLabel('Загрузить фото-референсы', { exact: true }).setInputFiles([
    { name: 'native-first.png', mimeType: 'image/png', buffer: image },
    { name: 'native-second.png', mimeType: 'image/png', buffer: image },
  ])
  await picker.page.getByText('native-second.png', { exact: true }).waitFor()
  assert.equal(picker.uploads.size, 2)
  assert.equal(picker.chunks.length, 2)
  assert.equal(picker.generations.length, 0)
  assert.deepEqual(picker.errors, [])
  await picker.context.close()
  console.log('PASS Android native picker expiry: both photos prepared before network, exact bytes uploaded, zero generation calls')
  const happy = await setup(375, { happyTrend: true })
  await happy.page.getByRole('heading', { name: 'HappyWan', exact: true }).waitFor()
  assert.equal(await happy.page.getByRole('slider', { name: 'Длительность HappyWan' }).inputValue(), '35')
  assert.equal(await happy.page.getByLabel('Формат кадра').inputValue(), '21:9')
  assert.equal(await happy.page.getByText('Фото 1: материал автора', { exact: true }).count(), 0)
  assert.equal(happy.quotes.length, 0)
  assert.equal(happy.generations.length, 0)
  assert.equal(await happy.page.getByRole('button', { name: 'Создать видео' }).isDisabled(), true)
  await upload(happy.page, 'Загрузить: Видео 1', 'viewer.mp4', 'video/mp4', video)
  await happy.page.getByRole('button', { name: 'Создать видео' }).click({ trial: true })
  assert.equal(happy.quotes.length, 1)
  assert.equal(happy.generations.length, 0)
  assert.deepEqual(happy.quotes[0].recipe.repeat_replacements, { 'video:0': 'https://owned.test/viewer.mp4' })
  assert.equal(happy.quotes[0].recipe.trend_id, 731)
  assert.equal(happy.quotes[0].recipe.prompt, '')
  assert.equal(await happy.page.getByRole('button', { name: 'Проверить настройки' }).count(), 0)
  await happy.page.getByRole('button', { name: 'Создать видео' }).click()
  await happy.page.getByText('Видео принято в работу.', { exact: true }).waitFor()
  assert.equal(happy.generations.length, 1)
  assert.equal(happy.generations[0].quote_hash, 'synthetic-quote')
  assert.equal(happy.generations[0].recipe.trend_id, 731)
  assert.deepEqual(happy.errors, [])
  await happy.context.close()
  console.log('PASS HappyWan trend restores settings, auto-quotes, and launches once only after deliberate submit')
  const low = await setup(375, { happyTrend: true, lowBalance: true })
  await upload(low.page, 'Загрузить: Видео 1', 'buyer.mp4', 'video/mp4', video)
  await low.page.getByRole('region', { name: 'Пополнение для генерации' }).waitFor()
  assert.equal(await low.page.getByRole('heading', { name: 'Пополнение баланса', exact: true }).count(), 0)
  assert.equal(await low.page.getByRole('button', { name: 'Создать видео' }).isDisabled(), true)
  await low.page.getByRole('button', { name: /Купить 100🍌/ }).click()
  await low.page.getByRole('heading', { name: 'Пополнение баланса', exact: true }).waitFor()
  await low.page.getByRole('button', { name: 'Закрыть пополнение' }).click()
  await low.page.getByRole('heading', { name: 'Пополнение баланса', exact: true }).waitFor({ state: 'hidden' })
  assert.equal(await low.page.getByText('buyer.mp4', { exact: true }).count(), 1)
  assert.equal(low.generations.length, 0)
  assert.deepEqual(low.errors, [])
  await low.context.close()
  console.log('PASS HappyWan repeat opens top-up only by choice and preserves uploaded references')
} finally {
  if (browser) await browser.close()
  server.kill('SIGTERM')
  await new Promise(resolve => server.exitCode !== null ? resolve() : server.once('exit', resolve))
  rmSync(root, { recursive: true, force: true })
}
