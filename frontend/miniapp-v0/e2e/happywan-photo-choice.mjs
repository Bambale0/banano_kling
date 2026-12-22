import assert from 'node:assert/strict'

export async function testHappyWanPhotoChoice(browser, origin, base) {
  // Two independent synthetic Telegram sessions; all API/provider requests are intercepted.
  // No real uploads, provider calls, user data, screenshots or trace recording.
  const errors = [], quotes = [], invalidProvider = [], publications = []
  let deniedFeedReads = 0
  let published = false
  let uploads = 0
  const draft = n => 'happywan-choice-draft:' + String(n).repeat(32)
  async function openActor(actor) {
    const page = await browser.newPage({ viewport:{width:390,height:844}, userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)' })
    page.setDefaultTimeout(10000)
    page.on('pageerror', value => errors.push(value.message))
    await page.addInitScript(actor => { window.Telegram={WebApp:{initData:'query_id=happywan-'+actor,initDataUnsafe:{},ready(){},expand(){},onEvent(){},offEvent(){}}} }, actor)
    const videoModel = { id:'happywan', label:'HappyWan', description:'Fixture', happywan_public_enabled:true, durations:[5], ratios:['adaptive','9:16'], supports:['text','video','edit'], costs:{'5':5}, quality_costs:{'720p':1}, wan_resolutions:['720P'] }
    const task = { id:123, task_id:'fixture-output', model:'happywan', gen_type:'video', result_url:'https://fixture.test/result.mp4', preview_url:'https://fixture.test/result.mp4', result_urls:[], prompt:'', prompt_hidden:true, reference_images:[],reference_videos:[], references_hidden:true, likes_count:0, shares_count:0,comments_count:0,aspect_ratio:'9:16',author:'Owner',publication_scope:'feed',feed_interactions_enabled:true,remixes:0,score:0,created_at:'2026-12-09T00:00:00Z' }
    const authorField = { key:'clothes', label:'Одежда', required:true, type:'text', max_length:80 }
    const ownerTask = { ...task, type:'video', status:'completed', model_label:'HappyWan', prompt_preview:'Synthetic owner result', prompt:'Synthetic owner result', cost:0,
      repeat_personalization_editor_enabled:true, repeat_image_choices_supported:true, repeat_user_fields:[authorField],
      publication_reference_images:['https://fixture.test/original-portrait.png','https://fixture.test/original-outfit.png'],
      publication_reference_image_indices:[0,1], selectable_repeat_reference_selection:{images:[0,1],videos:[]} }
    const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a++sAAAAASUVORK5CYII=','base64')
    await page.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url()), path = url.pathname
      if (path.endsWith('/telegram-web-app.js')) return route.fulfill({ contentType:'application/javascript',body:'// fixture' })
      if (url.hostname === 'fixture.test') return route.fulfill({ contentType:'image/png',body:image })
      if (url.origin !== origin) return route.abort()
      if (!path.includes('/mini-app/api/')) return route.continue()
      if (path.endsWith('/upload')) {
        const body = request.postDataJSON()
        assert.equal(actor,'owner')
        assert.equal(body.init_data,'query_id=happywan-owner')
        assert.equal(body.file_kind,'happywan_repeat_choice_image')
        assert.equal(body.data_base64,image.toString('base64'))
        uploads++
        return route.fulfill({ json:{ ok:true, id:String(uploads), url:draft(uploads), filename:body.filename, kind:'image', size:image.length } })
      }
      const body = request.method() === 'POST' && request.postData() ? request.postDataJSON() : {}
      let payload = {ok:true}
      if (path.endsWith('/bootstrap')) payload = {ok:true, telegram_id:actor === 'owner' ? 424242 : 424243, first_name:'Synthetic',last_name:'Fixture',photo_url:'', credits:1000, is_admin:false, telegram_chat_available:true,bot_username:'fixture_bot',mini_app_url:base,actions:[],payment_packages:[], image_models:[],video_models:[videoModel],recent_tasks:actor === 'owner' ? [ownerTask] : [],saved_references:[]}
      else if (path.endsWith('/task-detail')) {
        assert.equal(actor,'owner')
        assert.equal(body.task_id,ownerTask.task_id)
        payload = {ok:true,task:ownerTask}
      } else if (path.endsWith('/generations/share')) {
        assert.equal(actor,'owner')
        assert.equal(body.init_data,'query_id=happywan-owner')
        publications.push(body)
        published = true
        payload = {ok:true,feed_item:{...task,is_mine:true}}
      } else if (path.endsWith('/feed/item')) {
        if (!published) {
          deniedFeedReads++
          return route.fulfill({ status:404,json:{ok:false,error:'Ничего не найдено'} })
        }
        payload = {ok:true,feed_item:task}
      }
      else if (path.endsWith('/feed')) payload = {ok:true,feed:published ? [task] : []}
      else if (path.endsWith('/prompts')) payload = {ok:true,prompts:[]}
      else if (path.endsWith('/wan3/repeat-plan')) {
        assert.equal(body.source_feed_gen_id,123)
        if (!published) return route.fulfill({ status:404,json:{ok:false,error:'Ничего не найдено'} })
        assert.equal(actor,'viewer')
        const submittedField = publications[0].repeat_user_fields[0]
        payload = {ok:true,source_feed_gen_id:123,repeat_plan_hash:'published-catalog',recipe:{model:'happywan',scenario:'reference',prompt:'',duration:5,resolution:'720P',aspect_ratio:'9:16',audio:false,output_format:'mp4',return_last_frame:false},slots:[{key:'image:1',kind:'image',role:'reference',index:1,binding:'choice'}],repeat_user_fields:[{...authorField,image_choices:submittedField.image_choices.map((choice,index) => ({...choice,image_url:'https://fixture.test/published-'+index+'.png'}))}]}
      } else if (path.endsWith('/wan3/quote')) {
        quotes.push(body)
        payload={ok:true,quote_hash:'quote-'+quotes.length,reserve_cost:4,billing_duration_seconds:5,source_video_duration_seconds:0,tariff_missing:false,admin_free:false,auto_duration:false}
      } else if (/generate|payment|remix|share/.test(path)) {
        invalidProvider.push(path); return route.abort()
      }
      return route.fulfill({ json:payload })
    })
    return page
  }
  const owner = await openActor('owner')
  const consents = []
  owner.on('dialog', async dialog => { consents.push(dialog.message()); await dialog.accept() })
  await owner.goto(base + '?tgWebAppData=query_id%3Dhappywan-owner',{waitUntil:'networkidle'})
  await owner.getByRole('button',{name:'Студия',exact:true}).click()
  await owner.getByRole('button',{name:/HappyWan.*Готово/}).click().catch(async error => { console.error(await owner.locator('body').innerText(), errors); throw error })
  await owner.getByRole('button',{name:'Опубликовать',exact:true}).click()
  const picker = owner.getByLabel('Добавить изображение варианта')
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a++sAAAAASUVORK5CYII=','base64')
  for (const [file,label] of [['coat.png','Новое пальто'],['jacket.png','Новая куртка']]) {
    await picker.setInputFiles({name:file,mimeType:'image/png',buffer:png})
    await owner.getByRole('textbox',{name:'Название варианта '+file.replace('.png','')}).fill(label)
  }
  await owner.getByRole('button',{name:'Увеличить Фото 2',exact:true}).click()
  const zoom = owner.getByRole('dialog',{name:'Фото 2'})
  await zoom.waitFor()
  assert.match(await zoom.locator('img').getAttribute('src'),/original-outfit/)
  await owner.keyboard.press('Escape')
  await zoom.waitFor({state:'hidden'})
  await owner.getByRole('button',{name:'Фото 2',exact:true}).click()
  assert.equal(await owner.getByLabel('Фото для варианта Одежда').inputValue(),'1')
  assert.equal(await owner.getByText('Файлы для передачи не выбраны',{exact:true}).count(),0)
  assert.equal(await owner.getByRole('group',{name:'Референсы для повтора'}).count(),1)
  assert.equal(await owner.getByRole('button',{name:'Фото 2 для повтора'}).isDisabled(),true)
  assert.equal(await owner.getByRole('checkbox',{name:/для повторов/}).count(),0)
  assert.equal(uploads,2)
  assert.deepEqual(publications,[])
  const page = await openActor('viewer')
  const repeatUrl = base + '?tgWebAppData=query_id%3Dhappywan-viewer&startapp=remix_123'
  await page.goto(repeatUrl,{waitUntil:'networkidle'})
  assert.equal(await page.getByRole('button',{name:'Новое пальто'}).count(),0)
  assert.equal(deniedFeedReads,1)
  assert.deepEqual(quotes,[])
  await owner.getByRole('button',{name:'Опубликовать',exact:true}).first().click()
  await owner.getByText(/Опубликовано /).first().waitFor().catch(async error => { console.error(await owner.locator('body').innerText(), errors, publications); throw error })
  assert.equal(publications.length,1)
  assert.equal(consents.length,1)
  assert.match(consents[0], /согласие на исходники/)
  assert.match(consents[0], /Опубликованную работу смогут повторять другие пользователи/)
  const saved = publications[0]
  assert.deepEqual(saved.repeat_reference_image_indices,[])
  assert.deepEqual(saved.repeat_reference_video_indices,[])
  assert.equal(saved.repeat_user_fields[0].image_slot_index,1)
  assert.deepEqual(saved.repeat_user_fields[0].image_choices.map(item => item.image_url),[draft(2),draft(1)])
  await page.goto(repeatUrl,{waitUntil:'networkidle'})
  const form=page.getByTestId('happywan-form')
  await form.waitFor().catch(async error => { console.error('fixture page', await page.locator('body').innerText(), errors); throw error })
  const create=form.getByRole('button',{name:'Создать видео'})
  assert.equal(await create.isDisabled(),true)
  assert.equal(await form.getByRole('button',{name:'Проверить настройки'}).count(),0)
  await form.getByRole('button',{name:'Новое пальто'}).click()
  await create.click({trial:true})
  assert.deepEqual(quotes[0].recipe.repeat_user_values,{clothes:saved.repeat_user_fields[0].image_choices.find(item => item.label === 'Новое пальто').id})
  assert.deepEqual(quotes[0].recipe.reference_image_urls,[])
  await form.getByRole('button',{name:'Новая куртка'}).click()
  assert.equal(await create.isDisabled(),true)
  await create.click({trial:true})
  assert.deepEqual(quotes[1].recipe.repeat_user_values,{clothes:saved.repeat_user_fields[0].image_choices.find(item => item.label === 'Новая куртка').id})
  assert.equal(quotes.length,2)
  assert.deepEqual(quotes.map(body => body.recipe.source_feed_gen_id),[123,123])
  assert.deepEqual(invalidProvider,[])
  assert.deepEqual(errors,[])
  await owner.close()
  await page.close()
  console.log('PASS HappyWan owner publishes only chosen photos; viewer re-quotes exact choice without generation')
}
