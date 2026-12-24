import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtempSync, rmSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { chromium } from 'playwright'
import { expireClearedPickerFiles } from './native-picker-lifetime.mjs'

const port = Number(process.env.HAPPYWAN_TRENDS_E2E_PORT || 4188)
const origin = 'http://127.0.0.1:' + port
const base = origin + '/mini-app/'
const root = mkdtempSync(join(tmpdir(), 'happywan-manual-trend-'))
symlinkSync(resolve('out'), join(root, 'mini-app'), 'dir')
const server = spawn('python3', ['-m', 'http.server', String(port), '--bind', '127.0.0.1', '--directory', root], { stdio: 'ignore' })
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a++sAAAAASUVORK5CYII=', 'base64')
const models = ['happywan', 'happywan_prime'].map((id,i) => ({ id, label:i ? 'HappyWan Prime' : 'HappyWan', happywan_public_enabled:true, durations:[5], ratios:['9:16'], supports:['text','imgtxt','video','edit'], costs:{5:5}, quality_costs:{'720p':1}, wan_resolutions:['720P'] }))
const draft = 'happywan-choice-draft:' + 'a'.repeat(32)
const media = 'https://fixture.test/'
const prompt = 'PRIVATE TEST ONLY: Animate Image1 wearing Image2'
let browser
try {
  const deadline = Date.now() + 20000
  while (true) {
    try { if ((await fetch(base)).ok) break } catch {}
    if (Date.now() > deadline) throw new Error('Static UI not available')
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  browser = await chromium.launch({ executablePath: process.env.HAPPYWAN_TRENDS_CHROMIUM || undefined })
  for (const [i, {id:model}] of models.entries()) {
    const context = await browser.newContext({ viewport:{width:i ? 390 : 320,height:844},serviceWorkers:'block',userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148' })
    const page = await context.newPage()
    page.setDefaultTimeout(12000)
    const errors = [], forbidden = [], submitted = []
    const uploads = new Map(), chunks = new Set()
    let card
    let coatAttempts = 0
    const signed = 'query_id=happywan-trend-e2e-' + model
    page.on('pageerror', e => errors.push(e.message))
    await page.addInitScript(signed => { window.Telegram={WebApp:{initData:signed,initDataUnsafe:{},ready(){},expand(){},onEvent(){},offEvent(){}}} }, signed)
    await page.addInitScript(expireClearedPickerFiles)
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url()), path = url.pathname
      if (path.endsWith('/telegram-web-app.js')) return route.fulfill({ contentType:'application/javascript',body:'// synthetic' })
      if (url.hostname === 'fixture.test' && request.method() === 'GET') return route.fulfill({contentType:'image/png',body:png})
      if (url.origin !== origin) return route.abort()
      if (!path.includes('/mini-app/api/')) {
        if (request.method() === 'GET' && !/(^|\/)api(\/|$)/i.test(path)) return route.continue()
        forbidden.push(path)
        return route.abort()
      }
      const body = request.postData() && request.headers()['content-type']?.includes('application/json') ? request.postDataJSON() : {}
      const endpoint = path.split('/mini-app/api/')[1]
      let result = {ok:true}
      switch(endpoint) {
        case 'bootstrap': result={ok:true, telegram_id:424242, first_name:'Synthetic',last_name:'Admin',photo_url:'',credits:0,is_admin:true,telegram_chat_available:true,bot_username:'fixture_bot',mini_app_url:base,actions:[],payment_packages:[],image_models:[],video_models:models,recent_tasks:[],saved_references:[]}; break
        case 'prompts': result={ok:true,prompts:card ? [card] : []}; break
        case 'feed': result={ok:true,feed:[]}; break
        case 'wan3/upload/init':
          assert.equal(body.init_data,signed); uploads.set(body.upload_id,body)
          result={ok:true,upload_id:body.upload_id,chunk_size:1024}; break
        case 'wan3/upload/chunk':
          assert.ok(uploads.has(body.upload_id))
          assert.deepEqual(Buffer.from(body.chunk_base64,'base64'),png); chunks.add(body.upload_id); break
        case 'wan3/upload/complete': {
          const item = uploads.get(body.upload_id)
          assert.ok(item && chunks.has(body.upload_id))
          result={ok:true,url:media+item.filename,filename:item.filename,kind:item.kind,size:png.length}; break
        }
        case 'upload':
          assert.equal(body.init_data,signed)
          assert.deepEqual(Buffer.from(body.data_base64,'base64'),png)
          if (body.filename === 'coat.png') {
            assert.equal(body.file_kind,'happywan_repeat_choice_image')
            coatAttempts++
            if (coatAttempts === 1) return route.fulfill({ status:422,json:{ok:false,error:'Не удалось загрузить изображение'} })
            result={ok:true,id:'1',url:draft,filename:body.filename,kind:'image',size:png.length}
          } else {
            assert.equal(body.filename,'cover.png')
            result={ok:true,id:'2',url:media+'cover.png',filename:body.filename,kind:'image',size:png.length}
          }
          break
        case 'prompts/submit': {
          submitted.push(body)
          assert.equal(body.init_data,signed)
          assert.equal(body.model,model); assert.equal(body.prompt_text,prompt)
          assert.equal(body.preview_url,media+'cover.png')
          const settings=body.generation_settings
          assert.equal(settings.wan3_recipe.model,model)
          assert.deepEqual(settings.wan3_recipe.reference_image_urls,[media+'portrait.png', media+'original.png'])
          assert.deepEqual(settings.wan3_replacement_keys,['image:1'])
          assert.deepEqual(settings.wan3_reference_labels,{'image:1':'Ваше лицо с макияжем'})
          const [field]=settings.happywan_repeat_fields
          assert.equal(field.image_slot_index,1); assert.equal(field.allow_custom_image,true)
          assert.deepEqual(field.image_choices.map(option => [option.label,option.image_url]),[['Пальто',draft]])
          card={id:77,title:body.title,description:'',prompt_text:'',prompt_hidden:true,category:'video',model,tags:body.tags,author_id:424242,status:'approved',likes:0,uses_count:0,preview_url:body.preview_url,generation_settings:{kind:'video',model,preview_type:'image'}}
          result={ok:true,prompt:card}; break
        }
        default:
          if (/generate|payment|quote|remix|share|submit/i.test(endpoint)) {
            forbidden.push(endpoint)
            return route.abort()
          }
      }
      return route.fulfill({json:result})
    })
    await page.goto(base+'?tgWebAppData='+encodeURIComponent(signed),{waitUntil:'networkidle'})
    await page.getByRole('button',{name:'Добавить',exact:true}).click()
    await page.getByRole('button',{name:'Видео-тренд',exact:true}).click()
    const form=page.locator('section').filter({hasText:'Новый тренд'})
    await form.getByLabel('Видео-нейросеть').selectOption(model)
    await form.getByPlaceholder('Название тренда').fill('Синтетический '+model)
    await form.getByLabel('Что должно происходить?').fill(prompt)
    const file = name => ({name,mimeType:'image/png',buffer:png})
    await form.getByLabel('Добавить фото',{exact:true}).setInputFiles(['portrait.png','original.png'].map(file))
    await form.getByLabel('При повторе: Image1',{exact:true}).selectOption('fixed')
    await form.getByLabel('При повторе: Image2',{exact:true}).waitFor()
    assert.equal(await form.getByLabel('Подпись фото: Image1',{exact:true}).count(),0)
    await form.getByLabel('Подпись фото: Image2',{exact:true}).fill('Ваше лицо с макияжем')
    const options=form.getByRole('region',{name:'Варианты фото HappyWan'})
    await options.getByRole('button',{name:'Добавить параметр'}).click()
    assert.equal(await options.getByLabel('Какое фото заменить?').inputValue(),'1')
    assert.deepEqual(await options.getByLabel('Какое фото заменить?').locator('option').allTextContents(),['Выберите фото','Фото 2'])
    // A cancelled selection and a failed upload must not add an option.
    await options.getByLabel('Добавить изображение варианта').setInputFiles([])
    assert.equal(coatAttempts,0)
    await options.getByLabel('Добавить изображение варианта').setInputFiles(file('coat.png'))
    await options.getByRole('alert').waitFor()
    assert.equal(coatAttempts,1)
    assert.equal(await options.getByLabel('Добавить изображение варианта').inputValue(),'')
    assert.deepEqual(submitted,[])
    await options.getByLabel('Добавить изображение варианта').setInputFiles(file('coat.png'))
    await options.getByRole('textbox',{name:'Название варианта coat'}).fill('Пальто')
    await form.getByLabel('Preview тренда',{exact:true}).setInputFiles(file('cover.png'))
    await form.locator('img[alt="Preview тренда"]').waitFor()
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth+1),false)
    await form.getByRole('button',{name:'Опубликовать тренд',exact:true}).click()
    await page.getByText('Синтетический '+model,{exact:true}).first().waitFor()
    assert.equal(submitted.length,1)
    assert.equal(coatAttempts,2)
    assert.deepEqual(forbidden,[])
    assert.deepEqual(errors,[])
    await context.close()
    console.log('PASS admin manual curated trend browser: '+model)
  }
} finally {
  await browser?.close()
  server.kill('SIGTERM')
  rmSync(root,{recursive:true,force:true})
}
