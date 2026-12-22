import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { chromium, devices, webkit } from 'playwright'

// Fully synthetic Telegram session and API. No request leaves this fixture.
const origin = 'http://127.0.0.1:4228'
const base = origin + '/mini-app/'
const root = mkdtempSync(join(tmpdir(), 'profile-publications-'))
symlinkSync(resolve('out'), join(root, 'mini-app'), 'dir')
const server = spawn('python3', ['-m', 'http.server', '4228', '--bind', '127.0.0.1', '--directory', root], { stdio: 'ignore' })
const photo = { id: 401, task_id: 'photo-fixture', model: 'banana_pro', gen_type: 'image', result_url: origin + '/photo.svg',
  result_urls: [], publication_scope: 'feed', is_profile_visible: true, is_mine: true, author: 'Fixture',
  author_referral_code: 'OWN12345', likes_count: 7, shares_count: 5, comments_count: 0, remixes: 23, created_at: '2026-12-19T13:00:00Z' }
const video = { ...photo, id: 402, task_id: 'video-fixture', gen_type: 'video', result_url: origin + '/video.mp4', remixes: 3 }
const other = { ...photo, id: 403, task_id: 'other-fixture', is_mine: false, can_remove: true, feed_blurred: true,
  author_referral_code: 'OTH12345', remixes: 17 }
const photoSVG = '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160"><rect width="160" height="160" fill="#db2777"/></svg>'
const videoFile = readFileSync(new URL('./fixtures/genjutsu-result.mp4', import.meta.url))
const trash = 'Убрать фото из профиля'
let browser
try {
  const deadline = Date.now() + 15000
  while (!(await fetch(base).then(r => r.ok, () => false))) {
    assert.ok(Date.now() < deadline, 'Static export unavailable')
    await new Promise(resolve => setTimeout(resolve, 125))
  }
  const browserMatrix = [[chromium,'Pixel 7'],[webkit,'iPhone 13']].filter(([engine]) =>
    !process.env.PROFILE_PUBLICATIONS_E2E_BROWSER || engine.name() === process.env.PROFILE_PUBLICATIONS_E2E_BROWSER)
  assert.ok(browserMatrix.length, 'Unknown profile publications browser selection')
  for (const [engine, device] of browserMatrix) {
    browser = await engine.launch({ headless: true })
    const context = await browser.newContext(devices[device])
    const page = await context.newPage()
    let mutationCount = 0
    let removed = false
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    await context.addInitScript(() => {
      window.Telegram = { WebApp:{ initData:'query_id=profile-test', initDataUnsafe:{}, ready(){}, expand(){}, onEvent(){}, offEvent(){} } }
    })
    await context.route('**/*', async route => {
      const req = route.request()
      const url = new URL(req.url())
      if (url.origin !== origin) return route.abort()
      if (url.pathname === '/photo.svg') return route.fulfill({ contentType:'image/svg+xml', body:photoSVG })
      if (url.pathname === '/video.mp4') return route.fulfill({ contentType:'video/mp4', body:videoFile })
      if (url.pathname.endsWith('/telegram-web-app.js')) return route.fulfill({ contentType:'application/javascript', body:'// synthetic' })
      if (!url.pathname.includes('/mini-app/api/')) return route.continue()
      const endpoint = url.pathname.split('/mini-app/api/')[1]
      if (endpoint === 'bootstrap') return route.fulfill({json:{ok:true, telegram_id:100001, first_name:'Fixture',
        telegram_username:'synthetic', referral_code:'OWN12345', credits:100, bot_username:'fixture_bot', is_admin:true,
        telegram_chat_available:true, mini_app_url:base, image_models:[], video_models:[], recent_tasks:[], actions:[]}})
      if (endpoint === 'feed/profile' || endpoint === 'feed/my') {
        const isOther = req.postDataJSON()?.referral_code === 'OTH12345'
        return route.fulfill({json:{ok:true, profile:{referral_code:isOther?'OTH12345':'OWN12345',
          display_name:isOther?'Другой автор':'Fixture', posts_count:isOther?1:removed?1:2,
          likes_count:0, shares_count:0, remixes_count:isOther?17:removed?3:26},
          feed:isOther?[other]:removed?[video]:[photo,video]}})
      }
      if (endpoint === 'generations/share') {
        mutationCount++
        assert.equal(req.method(), 'POST')
        const { task_id, publication_scope } = req.postDataJSON()
        assert.deepEqual({ task_id, publication_scope }, { task_id:'photo-fixture', publication_scope:'private' })
        if (mutationCount === 1) return route.fulfill({status:503, json:{ok:false}})
        removed = true
        return route.fulfill({json:{ok:true, removed:true}})
      }
      return route.fulfill({json:{ok:true, feed:[], prompts:[], categories:[], christmas_theme_enabled:false}})
    })
    await page.goto(base, { waitUntil:'domcontentloaded' })
    await page.getByRole('button', { name:'Профиль', exact:true }).click()
    const badge = page.locator('[aria-label="Повторов: 23"]')
    await badge.waitFor()
    await badge.scrollIntoViewIfNeeded()
    await page.waitForFunction(() => {
      const card = document.querySelector('[aria-label="Повторов: 23"]')?.closest('article')
      const img = card?.querySelector('img')
      return Boolean(img?.complete && img.naturalWidth && getComputedStyle(img).opacity === '1')
    }).catch(async error => {
      // Preserve the actual painted-image assertion and distinguish a failed
      // request from a decoded image stuck behind its loading placeholder.
      console.error(device, await badge.evaluate(node => {
        const image = node.closest('article')?.querySelector('img')
        return { complete: image?.complete, width: image?.naturalWidth,
          opacity: image && getComputedStyle(image).opacity }
      }))
      throw error
    })
    const painted = await badge.evaluate(node => {
      // elementsFromPoint ignores pointer-events:none. Enable hit-testing only
      // during this assertion to verify the text is painted above the media.
      const was = node.style.pointerEvents
      node.style.pointerEvents = 'auto'
      try {
        const r = node.getBoundingClientRect()
        const x = r.x + r.width / 2, y = r.y + r.height / 2
        const hit = document.elementFromPoint(x, y)
        return { visible: node.contains(hit), target: hit?.tagName, x, y, z: getComputedStyle(node).zIndex }
      } finally { node.style.pointerEvents = was }
    })
    assert.ok(painted.visible, `${device}: repeat badge was covered by the loaded thumbnail (${JSON.stringify(painted)})`)
    assert.equal(await page.getByText('повторов', {exact:true}).locator('..').textContent(), '26повторов')
    assert.equal(await page.getByRole('button', {name:trash,exact:true}).count(), 0)
    const openCards = page.getByRole('button', {name:'Открыть публикацию', exact:true})
    await openCards.nth(1).click()
    const close = page.getByRole('button', {name:'Закрыть',exact:true})
    await close.waitFor()
    assert.equal(await page.getByRole('button', {name:trash,exact:true}).count(), 0, 'Own videos are excluded')
    await close.click()
    await openCards.first().click()
    const remove = page.getByRole('button', {name:trash,exact:true})
    await remove.click()
    const dialog = page.getByRole('alertdialog')
    await dialog.getByText(/исчезнет из профиля и ленты.*останется в истории/i).waitFor()
    await dialog.getByRole('button', {name:'Отмена',exact:true}).click()
    assert.equal(mutationCount, 0)
    await remove.click()
    await dialog.getByRole('button', {name:'Убрать публикацию',exact:true}).click()
    await dialog.getByRole('alert').waitFor()
    assert.equal(mutationCount, 1)
    await dialog.getByRole('button', {name:'Убрать публикацию',exact:true}).click()
    await badge.waitFor({state:'detached'})
    await close.waitFor({state:'detached'})
    await page.getByText('повторов',{exact:true}).locator('..').filter({ hasText:'3повторов' }).waitFor()
    assert.equal(mutationCount, 2)
    await page.goto(base + '?startapp=profile_OTH12345', { waitUntil:'domcontentloaded' })
    await page.getByText('Другой автор',{exact:true}).waitFor()
    await page.getByRole('button', {name:'Открыть публикацию', exact:true}).click()
    await close.waitFor()
    assert.equal(await page.getByRole('button', {name:trash,exact:true}).count(), 0, 'Other-author photos excluded for admins')
    assert.deepEqual(errors, [])
    await context.close()
    await browser.close()
    browser = undefined
    console.log(`${device}: visible counts, own-photo cancellation/retry/unpublish, video and admin ownership gates`)
  }
} finally {
  await browser?.close()
  server.kill()
  rmSync(root, { force:true, recursive:true })
}
