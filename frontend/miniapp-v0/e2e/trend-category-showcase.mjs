// Live category showcase end-to-end regression with synthetic Telegram/initData.
// No real users, payments, providers or production networking.
// Tests mobile carousels, paginated folder, lazy muted video and private repeat UI.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdirSync, readFileSync } from 'node:fs'
import { chromium, devices } from 'playwright'

const port = 4328
const base = 'http://127.0.0.1:' + port
const server = spawn('python3', ['-m','http.server',String(port),'--bind','127.0.0.1','--directory','.e2e-server'], { stdio:'ignore' })
let browser
const photo = {
  id: 1401, title:'Свечи с возрастом', description:'Свой торт и число',
  category:'photo', tags:['trend'], status:'approved', model:null,
  prompt_text:'', likes:0, uses_count:0, author_id:999,
  preview_url:'/uploads/photo.jpg', repeat_cost:4,
  successful_runs_count:328,
  generation_settings:{kind:'image', ratio:'1:1', preview_type:'image',
    reference_count:1, user_fields:[{key:'Возраст',label:'Возраст',type:'number',required:true,max_length:160}]}
}
const compactVideo = '/uploads/trend-previews/live/' + 'a'.repeat(32) + '.mp4'
const video = {
  ...photo, id: 1402, title:'Живое видео', category:'video',
  tags:['trend','trend-video'], preview_url:'/uploads/motion.mp4', repeat_cost:14,
  preview_video_url:compactVideo, preview_poster_url:null,
  generation_settings:{kind:'video',ratio:'9:16',preview_type:'video',reference_count:1},
  badge:'new'
}
const legacyVideo = {
  ...video, id:1404, title:'Видео без расширения',
  preview_url:'/uploads/legacy-video?auth=synthetic', preview_video_url:undefined,
  generation_settings:{kind:'video', ratio:'9:16', reference_count:1},
  badge:undefined
}
let privateContentRequests = 0
let privatePrompt = "Use @Image1 in a garden"
let contentRevision = "v1"
let legacyPromptRequests = 0
let catalogRequests = 0
let fullVideoRequests = 0
let releaseCatalogRetry
const catalogRetry = new Promise(resolve => { releaseCatalogRetry = resolve })
let bootstrapRequests = 0
let releaseInitialBootstrap
const initialBootstrap = new Promise(resolve => { releaseInitialBootstrap = resolve })
let videoUploads = 0
let recentTasks = []
let adminMode = false
const category = {
  id: 101, title:'День рождения', emoji:'🧁', sort_order:0, revision:3,
  is_visible:true, total:4, items:[photo,video,legacyVideo]
}
const reels = {
  id: 102, title:'Липсинги', emoji:'🎵', sort_order:1,revision:1,
  is_visible:true,total:1,items:[video]
}
const recent = {
  id: 'recent', title:'Сначала новые', emoji:'', sort_order:-1,revision:0,
  is_visible:true,total:3,items:[legacyVideo,video,photo]
}

try {
  let ready = false
  for (let i=0;i<50;i++){
    try { ready=(await fetch(base+'/mini-app/')).ok } catch {}
    if(ready)break
    await new Promise(r=>setTimeout(r,100))
  }
  assert.equal(ready,true,'static export available')
  browser=await chromium.launch({headless:true})
  const context=await browser.newContext({...devices['iPhone 13']})
  const page=await context.newPage()
  page.setDefaultTimeout(20000)
  const errors=[]
  page.on('pageerror',err=>errors.push(err.message))
  await context.addInitScript(() => {
    window.Telegram={ WebApp: {
      initData:'query_id=synthetic-live-catalog', initDataUnsafe:{},
      ready(){}, expand(){}, onEvent(){},offEvent(){},
      openTelegramLink(){}, platform:'ios',
    }}
  })
  await context.route('**/*',async route=>{
    const url=new URL(route.request().url())
    if(url.pathname.endsWith('/telegram-web-app.js'))
      return route.fulfill({contentType:'application/javascript',body:'// test fixture'})
    if(url.pathname === compactVideo)
      return route.fulfill({contentType:'video/mp4',body:readFileSync('e2e/fixtures/seedance25-source.mp4')})
    if(url.pathname.endsWith('/uploads/motion.mp4') || url.pathname.endsWith('/uploads/legacy-video')){
      fullVideoRequests += 1
      return route.fulfill({contentType:'video/mp4',body:readFileSync('e2e/fixtures/seedance25-source.mp4')})
    }
    if(url.pathname.endsWith('/uploads/photo.jpg'))
      return route.fulfill({contentType:'image/jpeg',body:Buffer.from([255,216,255,224,0,16,74,70,73,70])})
    if(url.pathname.includes('/mini-app/api/')){
      let body={ok:true}
      if(url.pathname.endsWith('/seasonal-theme')){
        body={christmas_theme_enabled:true}
      }else if(url.pathname.endsWith('/bootstrap')){
        bootstrapRequests += 1
        if(bootstrapRequests === 1) await initialBootstrap
        body={ok:true, telegram_id:1601, first_name:'QA', credits:220, is_admin:adminMode,
          christmas_theme_enabled:true,
          telegram_chat_available:true, telegram_bot_start_required:false, bot_username:'qa_bot',
          mini_app_url:base+'/mini-app/', image_models:[{id:'banana_pro',label:'Nano Banana Pro',ratios:['1:1'], qualities:['2K'], max_references:8,costs:{}}],
          video_models:[{id:'seedance_2_5',label:'Seedance 2.5', supports:['imgtxt'], ratios:['9:16'],durations:[10],costs:{}}],
          recent_tasks:recentTasks, saved_references:[], actions:[], payment_packages:[]}
      }else if(url.pathname.endsWith('/wan3/upload/init')){
        const request=route.request().postDataJSON()
        assert.equal(request.kind,'trend_video_preview')
        body={ok:true, upload_id:request.upload_id, chunk_size:1024*1024,
          retry_policy:{chunk_retries:3,retry_delay_ms:250,finalization_budget_ms:360000}}
      }else if(url.pathname.endsWith('/wan3/upload/chunk')){
        assert.ok(route.request().postDataJSON().chunk_base64)
      }else if(url.pathname.endsWith('/wan3/upload/cancel')){
        body={ok:true,status:'cancelled'}
      }else if(url.pathname.endsWith('/wan3/upload/complete')){
        videoUploads += 1
        if (videoUploads === 1) {
          return route.fulfill({ status:400, json:{ok:false,error:'Формат файла не распознан',code:'validation_error'} })
        }
        body={ok:true, filename:'motion.mp4', kind:'video', url:'/uploads/motion.mp4'}
      }else if(url.pathname.endsWith('/trends/catalog')){
        catalogRequests += 1
        if (catalogRequests === 1) return route.abort('failed')
        if (catalogRequests === 2) await catalogRetry
        assert.equal(route.request().postDataJSON().include_recent,true)
        body={ok:true,categories:[recent,category,reels]}
      }else if(url.pathname.endsWith('/trends/category')){
        const p=route.request().postDataJSON()
        body={ok:true, category:{...category,items:undefined},page:p.page,total:4,has_more:p.page===1,
          items:p.page===1?[photo,video,legacyVideo]:[{...photo,id:1403,title:'Другой праздник'}]}
      }else if(url.pathname.endsWith('/admin/trends/content')){
        assert.equal(adminMode, true, 'Private content is requested only in admin mode')
        privateContentRequests += 1
        const p=route.request().postDataJSON()
        const card=p.prompt_id===video.id?video:photo
        if(p.op==='update'){
          assert.equal(p.revision,contentRevision)
          card.title=p.title
          privatePrompt=p.prompt_text
          contentRevision='v2'
        }
        body={ok:true,content:{id:card.id,title:card.title,prompt_text:privatePrompt,prompt_editable:true,revision:contentRevision}}
      }else if(url.pathname.endsWith('/admin/trends/categories')){
        const p=route.request().postDataJSON()
        if(p.op==='history') body={ok:true,result:[{
          id:'test-history',actor_telegram_id:999999999,action:'create',
          category_id:101,trend_id:null,created_at:'2026-10-15 09:00:00',
          before:null,after:{id:101,title:'День рождения',emoji:'🧁'}
        }]}
        else if(p.op==='search_trends') body={ok:true,result:{items:[],page:1,total:0,has_more:false}}
        else throw new Error('Unexpected mutation in read-only browser E2E: '+p.op)
      }else if(url.pathname.endsWith('/prompts')){
        legacyPromptRequests += 1
        body={ok:true,prompts:[photo,video]}
      }else if(url.pathname.endsWith('/feed')){
        body={ok:true,feed:[],models:[]}
      }else if(url.pathname.endsWith('/genjutsu')){
        body={ok:true,items:[],visible:false}
      }else if(url.pathname.endsWith('/prompts/detail')){
        body={ok:true,prompt:photo}
      }
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)})
    }
    if(url.origin===base) return route.continue()
    return route.abort()
  })
  await page.goto(base+'/mini-app/?tgWebAppData=query_id%3Dfixture',{waitUntil:'domcontentloaded'})
  const splash=page.locator('[data-christmas-splash]')
  await splash.waitFor()
  const splashImages=splash.locator('img')
  assert.equal(await splashImages.count(),1, 'Approved artwork must remain one composition')
  await splashImages.first().evaluate(img=>img.decode())
  assert.equal(await splashImages.first().evaluate(img=>img.naturalWidth),941)
  assert.equal(await splashImages.first().evaluate(img=>img.naturalHeight),1672)
  const checkSplash = async () => {
    const geometry = await splash.evaluate(el => {
      const img=el.querySelector('img'), bar=el.querySelector('[role="progressbar"]')
      const a=img.getBoundingClientRect(), b=bar.getBoundingClientRect()
      return { ratio:a.width/a.height, x:(b.x-a.x)/a.width, y:(b.y-a.y)/a.height,
        width:b.width/a.width, bottom:a.bottom, top:a.top, viewport:innerHeight }
    })
    assert.ok(Math.abs(geometry.ratio-941/1672)<.01, 'Artwork must not be stretched or cropped')
    assert.ok(Math.abs(geometry.x-.168)<.012 && Math.abs(geometry.y-.608)<.012, 'Loading bar aligned to approved art')
    assert.ok(geometry.top >= -1 && geometry.bottom<=geometry.viewport+1, 'Full portrait fits screen')
  }
  await checkSplash()
  const originalSplashViewport=page.viewportSize()
  for (const [width,height] of [[1280,900],[1366,768],[1920,1080],[1024,768]]) {
    await page.setViewportSize({width,height})
    await page.waitForFunction(() => {
      const img=document.querySelector('[data-christmas-splash] img')
      return img?.complete && img.naturalHeight===660 && img.currentSrc.includes('landscape-center')
    })
    await splashImages.first().evaluate(img=>img.decode())
    const geometry=await splash.evaluate(el=>{
      const img=el.querySelector('img'), bar=el.querySelector('[role="progressbar"]')
      const a=img.getBoundingClientRect(), b=bar.getBoundingClientRect()
      const bg=el.querySelector('.christmas-splash-landscape')
      const r=bg.getBoundingClientRect(), style=getComputedStyle(bg)
      return { w:r.width,h:r.height, left:r.left,top:r.top,display:style.display,
        vw:innerWidth,vh:innerHeight, ratio:a.width/a.height, y:(b.y-a.y)/a.height,
        x:(b.x-a.x)/a.width, barBottom:b.bottom, scrollWidth:document.documentElement.scrollWidth,
        topArt:getComputedStyle(bg,'::before').backgroundImage,bottomArt:getComputedStyle(bg,'::after').backgroundImage }
    })
    assert.notEqual(geometry.display,'none')
    assert.ok(Math.abs(geometry.w-width)<2 && Math.abs(geometry.h-height)<2, 'Landscape fills viewport')
    assert.ok(Math.abs(geometry.left)<2 && Math.abs(geometry.top)<2, 'Landscape starts at viewport origin')
    assert.ok(Math.abs(geometry.ratio-941/660)<.01, 'Logo composition is not distorted')
    assert.ok(Math.abs(geometry.x-.168)<.012 && Math.abs(geometry.y-(1017-450)/660)<.012, 'Landscape bar stays aligned')
    assert.ok(geometry.barBottom<=height+1 && geometry.scrollWidth<=width+1, 'No clipped controls or horizontal scroll')
    assert.match(geometry.topArt,/reference-top\.webp/)
    assert.match(geometry.bottomArt,/reference-bottom\.webp/)
    if(process.env.CHRISTMAS_QA_SCREENSHOTS){
      mkdirSync(process.env.CHRISTMAS_QA_SCREENSHOTS,{recursive:true})
      await page.screenshot({path:process.env.CHRISTMAS_QA_SCREENSHOTS+'/christmas-loader-desktop-'+width+'x'+height+'.png'})
    }
  }
  await page.setViewportSize(originalSplashViewport)
  await page.waitForFunction(() => {
    const img=document.querySelector('[data-christmas-splash] img')
    return img?.complete && img.naturalHeight===1672
  })
  await checkSplash()
  assert.equal(await splash.getByRole('progressbar').getAttribute('aria-valuenow'),null,'Indeterminate loading must not fabricate percentage')
  const splashQa=process.env.CHRISTMAS_QA_SCREENSHOTS
  if(splashQa){mkdirSync(splashQa,{recursive:true});await page.screenshot({path:splashQa+'/christmas-loader.png'})}
  releaseInitialBootstrap()
  await splash.waitFor({state:'detached'})
  // A failed catalog transport must release the spinner and permit retry.
  await page.getByRole('button',{name:'Повторить загрузку трендов'}).waitFor()
  assert.equal(await page.getByText('Трендов пока нет',{exact:true}).count(),0,
    'An unavailable catalog must not imply the catalog is empty')
  assert.equal(await page.locator('.animate-spin').count(),0,
    'A rejected catalog must not leave an infinite loading spinner')
  await page.getByRole('button',{name:'Повторить загрузку трендов'}).click()
  await page.getByRole('status',{name:'Загружаем тренды'}).waitFor()
  assert.equal(await page.getByText('Трендов пока нет',{exact:true}).count(),0)
  releaseCatalogRetry()
  const freshSection = page.getByRole('region',{name:'Сначала новые'})
  await freshSection.waitFor()
  assert.equal(await page.getByRole('button',{name:'Сначала новые',exact:true}).getAttribute('aria-pressed'),'true')
  assert.equal(await freshSection.getByRole('button',{name:/Открыть тренд/}).first().getAttribute('aria-label'),
    'Открыть тренд Видео без расширения')
  await page.getByRole('button',{name:'Актуальные',exact:true}).click()
  assert.equal(await page.getByRole('button',{name:'Актуальные',exact:true}).getAttribute('aria-pressed'),'true')
  await page.getByRole('button',{name:'Все тренды категории День рождения'}).waitFor()
  assert.equal(catalogRequests,2)
  assert.equal(legacyPromptRequests, 0, 'A successful catalog must not download and convert legacy grids')
  assert.equal(await page.getByText('Новинка',{exact:true}).count(),2)
  assert.equal(await page.getByRole('button',{name:'Все тренды категории Липсинги'}).count(),1)
  const live=page.getByRole('button',{name:'Открыть тренд Живое видео'}).first()
  await live.waitFor()
  // Deliberately keep admin metrics in the fixture to exercise stale-response defence.
  assert.doesNotMatch(await live.innerText(),/328 повторов/, 'Viewer tiles must hide private repeat counts')
  assert.equal(await page.getByLabel(/Успешных повторов/).count(),0)
  // A real compact clip plays even without a JPG, but the grid never fetches the source.
  await live.scrollIntoViewIfNeeded()
  const clip = live.locator('video.opacity-100')
  await clip.waitFor()
  assert.equal(await clip.getAttribute('poster'),null)
  assert.equal(await clip.evaluate(el => el.src),new URL(compactVideo+'#t=0.001',base).href)
  assert.equal(fullVideoRequests,0,'The grid must not fetch full original videos')
  const noExtension=page.getByRole('button',{name:'Открыть тренд Видео без расширения'}).first()
  assert.equal(await noExtension.locator('video').count(),0)
  const initialViewport = page.viewportSize()
  // Verify real exported seasonal files, no interception of controls, and
  // a static visual fallback on mobile and desktop with reduced motion.
  await page.locator('[data-christmas-theme="on"]').waitFor()
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.waitForFunction(() => document.querySelector('[data-christmas-motion="off"]')
    && document.querySelectorAll('.christmas-media video').length === 0)
  const seasonalImages = page.locator('.christmas-media img')
  assert.equal(await seasonalImages.count(), 2)
  for (const image of await seasonalImages.all()) {
    await image.evaluate(img => img.decode())
    assert.equal(await image.evaluate(img => img.naturalWidth), initialViewport.width < 640 ? 750 : 1672)
  }
  for (const name of ['christmas-top.mp4','christmas-bottom.mp4']) {
    const response = await context.request.get(base+'/mini-app/seasonal/christmas/'+name)
    assert.equal(response.status(), 200, 'Export contains '+name)
    assert.match(response.headers()['content-type'], /video\/mp4/)
    assert.ok((await response.body()).length < 320000, 'Seasonal video is bounded')
  }
  for (const layer of await page.locator('.christmas-media, .christmas-snow').all()) {
    assert.equal(await layer.evaluate(el => getComputedStyle(el).pointerEvents), 'none')
  }
  assert.equal(await live.evaluate(el => getComputedStyle(el, '::after').content), '""')
  const qa = process.env.CHRISTMAS_QA_SCREENSHOTS
  if (qa) mkdirSync(qa, { recursive:true })
  await page.setViewportSize({ width: 375, height: 640 })
  // Simulate an Android Telegram fullscreen header and device navigation area.
  await page.evaluate(() => {
    document.documentElement.style.setProperty('--tg-content-safe-area-inset-top', '80px')
    document.documentElement.style.setProperty('--tg-safe-area-inset-bottom', '28px')
  })
  const festiveLayout = async (minimumSnow, minimumBranchHeight) => {
    const decoration = await page.evaluate(() => {
      const bottom = document.querySelector('.christmas-media--bottom')
      const nav = document.querySelector('nav[aria-label="Разделы приложения"]')
      const snow = [...document.querySelectorAll('.christmas-flake')]
        .filter(el => getComputedStyle(el).display !== 'none')
      const b = bottom.getBoundingClientRect()
      const n = nav.getBoundingClientRect()
      return { snow: snow.length, largeSnow: snow.filter(el => parseFloat(getComputedStyle(el).fontSize) >= 20).length,
        branchHeight:b.height, branchBottom:b.bottom, navBottom:n.bottom,
        bottomDisplay:getComputedStyle(bottom).display,
        panelHeight:nav.querySelector('.christmas-nav-panel').getBoundingClientRect().height,
        topWidth:document.querySelector('.christmas-media--top').getBoundingClientRect().width, viewportWidth:innerWidth,
        viewportHeight:innerHeight, garlands:document.querySelectorAll('.christmas-garland').length }
    })
    assert.ok(decoration.snow >= minimumSnow, 'Snowfall is visibly dense: '+JSON.stringify(decoration))
    assert.ok(decoration.largeSnow >= 6, 'Large visible snow crystals')
    if (decoration.viewportWidth < 640) {
      assert.equal(decoration.bottomDisplay,'none','Mobile feed must not be obscured by gifts or oranges')
      assert.equal(decoration.branchHeight,0)
    } else {
      assert.ok(decoration.branchHeight >= minimumBranchHeight, 'Desktop bottom decoration remains')
      assert.ok(decoration.branchBottom <= decoration.viewportHeight + 1, 'Bottom decoration stays on screen')
    }
    assert.ok(decoration.garlands >= 2, 'Header and navigation carry their own garlands')
    assert.ok(decoration.topWidth >= decoration.viewportWidth * .95, 'Top branches span the viewport')
    assert.ok(decoration.panelHeight <= 105, 'Nav is compact, without an empty decorative extension')
    const tab = page.getByRole('navigation', {name:'Разделы приложения'}).getByRole('button',{name:'Тренды'})
    assert.ok(await tab.evaluate(el => {
      const r=el.getBoundingClientRect()
      const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)
      return !!hit && el.contains(hit)
    }), 'Decorative layers do not intercept the navigation')
  }
  await festiveLayout(32, 76)
  if (qa) await page.screenshot({path:qa+'/christmas-mobile.png', animations:'disabled'})
  await page.setViewportSize({width:1280,height:900})
  await page.evaluate(() => {
    document.documentElement.style.removeProperty('--tg-content-safe-area-inset-top')
    document.documentElement.style.removeProperty('--tg-safe-area-inset-bottom')
  })
  await festiveLayout(56, 90)
  for(const image of await seasonalImages.all()){
    await image.evaluate(img=>img.decode())
    assert.equal(await image.evaluate(img=>img.naturalWidth),1672)
  }
  if (qa) await page.screenshot({path:qa+'/christmas-desktop.png', animations:'disabled'})
  await page.setViewportSize({width:375,height:640})
  await page.evaluate(() => {
    document.documentElement.style.setProperty('--tg-content-safe-area-inset-top','80px')
    document.documentElement.style.setProperty('--tg-safe-area-inset-bottom','28px')
  })
  await page.emulateMedia({reducedMotion:'no-preference'})
  await live.click()
  const portraitDialog = page.getByRole('dialog')
  assert.match(await portraitDialog.locator('video').getAttribute('src'),/motion\.mp4/)
  await portraitDialog.locator('video').evaluate((video) => { video.style.aspectRatio = '9 / 16' })
  const layout = await portraitDialog.evaluate((dialog) => {
    const header = dialog.querySelector('[data-testid="trend-preview-header"]')
    const scroller = dialog.querySelector('[data-testid="trend-preview-scroll-region"]')
    const close = dialog.querySelector('[data-slot="dialog-close"]')
    if (!header || !scroller || !close) throw new Error('Trend preview requires a fixed header, scroll region and close button')
    return {
      top: dialog.getBoundingClientRect().top,
      bottom: dialog.getBoundingClientRect().bottom,
      headerBottom: header.getBoundingClientRect().bottom,
      scrollTop: scroller.getBoundingClientRect().top,
      closeTop: close.getBoundingClientRect().top,
      viewportHeight: window.innerHeight,
    }
  })
  assert.ok(layout.top >= 79, '9:16 preview must start below Telegram native header: ' + JSON.stringify(layout))
  assert.ok(layout.bottom <= layout.viewportHeight - 27, '9:16 preview must end above bottom inset: ' + JSON.stringify(layout))
  assert.ok(layout.closeTop >= 79, 'dialog close must remain below Telegram native header')
  assert.ok(layout.headerBottom <= layout.scrollTop + 2, 'title must be outside scrolling video region')
  await portraitDialog.getByRole('button', { name: 'Поделиться трендом' }).scrollIntoViewIfNeeded()
  assert.equal(await portraitDialog.getByRole('button', { name: 'Поделиться трендом' }).isVisible(), true)
  await portraitDialog.getByRole('button',{name:'Close'}).click()
  await page.evaluate(() => {
    document.documentElement.style.removeProperty('--tg-content-safe-area-inset-top')
    document.documentElement.style.removeProperty('--tg-safe-area-inset-bottom')
  })
  if (initialViewport) await page.setViewportSize(initialViewport)
  await page.getByRole('button',{name:'Все тренды категории День рождения'}).click()
  await page.getByRole('button',{name:'Показать ещё'}).click()
  await page.getByRole('button',{name:'Открыть тренд Другой праздник'}).waitFor()
  await page.getByRole('button',{name:'Открыть тренд Свечи с возрастом'}).click()
  assert.equal(await page.getByLabel(/Успешных повторов/).count(),0, 'Viewer category and preview must hide repeat counts')
  await page.getByRole('dialog').getByRole('button',{name:/Повторить/}).click()
  const repeat = page.getByRole('dialog')
  await repeat.getByText('Персонализируйте шаблон',{exact:true}).waitFor()
  await repeat.getByRole('button',{name:/Сгенерировать/}).waitFor()
  assert.equal(await repeat.locator('input[type="file"]').count(),1)
  assert.equal(await repeat.getByLabel('Возраст *').count(),1)
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
  // Verify real wiring from the new showcase to existing admin edit/deactivate
  // controls, not just a standalone component mock. No mutation is performed.
  adminMode = true
  await page.reload({waitUntil:'networkidle'})
  await page.getByRole('button',{name:'Категории',exact:true}).waitFor()
  assert.match(await page.getByRole('button',{name:'Открыть тренд Свечи с возрастом'}).innerText(),/328 повторов/)
  await page.getByRole('button',{name:'Добавить',exact:true}).click()
  await page.getByRole('button',{name:'Промо-видео',exact:true}).click()
  const previewUpload = page.getByLabel('Preview тренда', { exact:true })
  const fixture = {name:'motion.mp4', mimeType:'video/mp4', buffer:readFileSync('e2e/fixtures/seedance25-source.mp4')}
  await previewUpload.setInputFiles(fixture)
  await page.getByText(/Не удалось сохранить промо-видео/).waitFor()
  assert.equal(videoUploads,1)
  await page.getByRole('button',{name:'Повторить загрузку видео',exact:true}).click()
  await page.locator('video[src="/uploads/motion.mp4"]').waitFor()
  assert.equal(videoUploads,2)
  await page.getByRole('button',{name:'Закрыть',exact:true}).click()
  await page.getByRole('button',{name:'Открыть тренд Свечи с возрастом'}).click()
  const adminPreview = page.getByRole('dialog')
  await adminPreview.getByText('✅ Успешных повторов: 328').waitFor()
  await adminPreview.getByRole('button',{name:'Редактировать'}).click()
  await page.getByRole('dialog').getByText('Редактировать',{exact:true}).waitFor()
  await page.getByRole('dialog').getByRole('button',{name:'Close'}).click()
  await page.getByRole('button',{name:'Открыть тренд Свечи с возрастом'}).click()
  await page.getByRole('dialog').getByRole('button',{name:'Убрать тренд'}).waitFor()
  await page.getByRole('dialog').getByRole('button',{name:'Close'}).click()
  await page.getByRole('button',{name:'Открыть тренд Живое видео'}).first().click()
  await page.getByRole('dialog').getByRole('button',{name:'Редактировать'}).click()
  const editor=page.getByRole('dialog')
  await editor.getByLabel('Промпт тренда',{exact:true}).waitFor()
  assert.equal(await editor.getByLabel('Промпт тренда',{exact:true}).inputValue(),privatePrompt)
  await editor.getByLabel('Название тренда',{exact:true}).fill('Переименованное видео')
  await editor.getByLabel('Промпт тренда',{exact:true}).fill('Use @Image1 on a beach')
  await editor.getByRole('button',{name:'Сохранить название и промпт'}).click()
  await editor.getByText('Изменения сохранены',{exact:true}).waitFor()
  await editor.getByRole('button',{name:'Close'}).click()
  await page.getByRole('button',{name:'Открыть тренд Переименованное видео'}).first().click()
  await page.getByRole('dialog').getByRole('button',{name:'Редактировать'}).click()
  await page.getByRole('dialog').getByLabel('Промпт тренда',{exact:true}).waitFor()
  assert.equal(await page.getByLabel('Промпт тренда',{exact:true}).inputValue(),'Use @Image1 on a beach')
  await page.getByRole('dialog').getByRole('button',{name:'Close'}).click()
  await page.getByRole('button',{name:'Категории',exact:true}).click()
  const manager=page.getByRole('dialog')
  await manager.getByRole('button',{name:'Показать историю'}).click()
  await manager.getByText('create · Telegram 999999999').waitFor()
  await manager.getByText('Посмотреть до и после').click()
  await manager.getByText(/День рождения/).first().waitFor()
  assert.equal(legacyPromptRequests, 0, 'Admin catalog must not trigger hidden legacy prompt reads')
  await manager.getByRole('button',{name:'Close'}).click()
  await page.getByRole('button',{name:'Актуальные',exact:true}).click()
  await page.getByRole('button',{name:'Все тренды категории День рождения'}).click()
  await page.getByRole('button',{name:'Показать ещё'}).click()
  assert.match(await page.getByRole('button',{name:'Открыть тренд Другой праздник'}).innerText(),/328 повторов/)
  const contentReadsBeforeViewer = privateContentRequests
  adminMode = false
  await page.reload({waitUntil:'networkidle'})
  await page.getByRole('button',{name:'Все новые тренды'}).waitFor()
  assert.equal(await page.getByLabel(/Успешных повторов/).count(),0, 'Role change must hide cached statistics')
  assert.equal(privateContentRequests,contentReadsBeforeViewer)
  const idleRequests = bootstrapRequests
  await new Promise(resolve => setTimeout(resolve, 6_000))
  await page.waitForLoadState('networkidle')
  assert.equal(bootstrapRequests, idleRequests, 'Idle catalog must not reload the full app every five seconds')

  recentTasks = [{
    task_id:'pending-video', type:'video', model:'seedance_2_5', model_label:'Seedance 2.5',
    aspect_ratio:'9:16', status:'pending', created_at:'2026-12-02T17:00:00Z', prompt_preview:'Fixture', cost:14,
  }]
  const focusRefresh = page.waitForResponse(response => response.url().endsWith('/bootstrap'))
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await focusRefresh
  await page.waitForLoadState('networkidle')
  const activeRequests = bootstrapRequests
  await new Promise(resolve => setTimeout(resolve, 6_000))
  await page.waitForLoadState('networkidle')
  assert.equal(bootstrapRequests, activeRequests + 1, 'Pending video status must still refresh every five seconds')
  assert.deepEqual(errors,[])
  console.log('PASS: mobile user/admin counter policy, pagination, preview, role change, categories, repeat and audited history')
}finally{
  releaseCatalogRetry()
  if(browser)await browser.close()
  server.kill('SIGTERM')
}
