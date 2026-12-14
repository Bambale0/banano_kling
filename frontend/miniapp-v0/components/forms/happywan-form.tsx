'use client'

import { RepeatPersonalizationFields, repeatValuesComplete } from './repeat-personalization-fields'

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { GenerationFundingOffer } from '@/components/generation-funding-offer'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { MediaField } from './wan3-prime-form'
import {
  fetchHappyWanStatus, fetchWan3PrimeRepeatPlan, fetchWan3PrimeTrendPlan, generateHappyWan, quoteHappyWan, Wan3PrimeApiError, wan3SafeError,
  type HappyWanDefaults, type HappyWanGenerateRequest, type HappyWanModel,
  type HappyWanRatio, type HappyWanRecipe, type HappyWanScenario,
  type Wan3PrimeGenerateResponse, type Wan3PrimeQuoteResponse, type Wan3PrimeResolution, type Wan3PrimeRepeatPlan,
} from '@/lib/wan3-prime-api'

export function isHappyWanModel(value?: string | null): value is HappyWanModel {
  return value === 'happywan' || value === 'happywan_prime'
}

const MODES: Array<[HappyWanScenario, string]> = [
  ['reference', 'По референсам'], ['text', 'По тексту'], ['frames', 'По кадрам'],
  ['edit', 'Редактировать видео'], ['extend', 'Продолжить видео'],
]
const RATIOS: HappyWanRatio[] = ['adaptive', '9:16', '16:9', '1:1', '4:3', '3:4', '21:9']
const RESOLUTIONS: Wan3PrimeResolution[] = ['480P', '720P', '1080P']
const CARD = 'min-w-0 space-y-3 rounded-2xl border border-border/50 bg-secondary/20 p-3 sm:p-4'

export function initialHappyWanRecipe(model: HappyWanModel, defaults: HappyWanDefaults = {}): HappyWanRecipe {
  return {
    model, scenario: 'reference', prompt: '',
    resolution: defaults.resolution && RESOLUTIONS.includes(defaults.resolution) ? defaults.resolution : '720P',
    aspect_ratio: defaults.aspect_ratio && RATIOS.includes(defaults.aspect_ratio) ? defaults.aspect_ratio : 'adaptive',
    duration: Number.isInteger(defaults.duration) && (defaults.duration === -1 || (defaults.duration! >= 2 && defaults.duration! <= 45)) ? defaults.duration! : 5,
    audio: defaults.audio !== false, output_format: 'mp4', return_last_frame: false, nsfw_checker: true,
    first_frame_url: null, last_frame_url: null,
    reference_image_urls: [], reference_video_urls: [], reference_audio_urls: [],
  }
}

function issueFor(recipe: HappyWanRecipe) {
  if (recipe.prompt.length > 20000) return 'Промпт — не более 20 000 символов.'
  if (['text', 'edit', 'extend'].includes(recipe.scenario) && !recipe.prompt.trim()) return 'Опишите желаемый результат.'
  if (recipe.scenario === 'reference' && !recipe.reference_image_urls.length && !recipe.reference_video_urls.length && !recipe.reference_audio_urls.length) return 'Добавьте хотя бы один референс.'
  if (recipe.scenario === 'frames' && !recipe.first_frame_url && !recipe.last_frame_url) return 'Добавьте начальный или конечный кадр.'
  if (['edit', 'extend'].includes(recipe.scenario) && recipe.reference_video_urls.length !== 1) return 'Добавьте одно исходное видео.'
  return ''
}

interface Props {
  model?: HappyWanModel
  credits: number
  draftOnly?: boolean
  disabled?: boolean
  trendId?: number
  publicationSourceId?: number
  onDraftChange?: (draft: { recipe: HappyWanRecipe; issue: string | null; busy: boolean }) => void
  isAdmin?: boolean
  defaults?: HappyWanDefaults
  modelSelector?: ReactNode
  onQueued?: (result: Wan3PrimeGenerateResponse) => void | Promise<void>
}

export function HappyWanForm({ model, defaults, modelSelector, onQueued, credits, isAdmin, draftOnly, disabled, trendId, publicationSourceId, onDraftChange }: Props) {
  const repeat = !draftOnly && Boolean(trendId || publicationSourceId)
  const [recipe, setRecipe] = useState(() => initialHappyWanRecipe(model || 'happywan', defaults))
  const [plan, setPlan] = useState<Wan3PrimeRepeatPlan<HappyWanRecipe> | null>(null)
  const [planError, setPlanError] = useState('')
  const [planRetry, setPlanRetry] = useState(0)
  const [pro, setPro] = useState(false)
  const [pending, setPending] = useState(0)
  const [uploadIssues, setUploadIssues] = useState<Record<string, boolean>>({})
  const [quoting, setQuoting] = useState(false)
  const [quoteError, setQuoteError] = useState('')
  const [quoteRefresh, setQuoteRefresh] = useState(0)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [approved, setApproved] = useState<{ snapshot: string; quote: Wan3PrimeQuoteResponse } | null>(null)
  const [result, setResult] = useState<Wan3PrimeGenerateResponse | null>(null)
  const [attempted, setAttempted] = useState(false)
  const frozen = useRef<HappyWanGenerateRequest | null>(null)
  const lock = useRef(false)
  const drafts = useRef<Partial<Record<HappyWanScenario, HappyWanRecipe>>>({})
  const snapshot = JSON.stringify(recipe)
  const currentSnapshot = useRef(snapshot)
  currentSnapshot.current = snapshot
  const quote = approved?.snapshot === snapshot ? approved.quote : null
  const unknown = attempted && (!result || result.status === 'unknown')
  const working = pending > 0 || sending
  const locked = working || attempted || Boolean(disabled)
  const uploadIssue = Object.values(uploadIssues).some(Boolean) ? 'Завершите загрузку или удалите незагруженные файлы.' : ''
  const repeatFields = plan?.repeat_user_fields || []
  const personalizationIssue = repeatValuesComplete(repeatFields, recipe.repeat_user_values || {}) ? '' : 'Заполните параметры повтора и выберите необходимые варианты фото.'
  const issue = uploadIssue || (repeat
    ? !plan || plan.slots.some(slot => slot.binding === 'upload' && !recipe.repeat_replacements?.[slot.key])
      ? 'Загрузите файлы для всех заменяемых мест.' : personalizationIssue
    : issueFor(recipe))
  const mediaMode = !repeat && ['reference', 'edit', 'extend'].includes(recipe.scenario)
  useEffect(() => {
    if (draftOnly) onDraftChange?.({ recipe, issue: issue || null, busy: working })
  }, [draftOnly, issue, onDraftChange, recipe, working])
  useEffect(() => {
    if (!repeat) return
    const controller = new AbortController()
    setPlan(null)
    setPlanError('')
    const request = trendId ? fetchWan3PrimeTrendPlan<HappyWanRecipe>(trendId, controller.signal)
      : fetchWan3PrimeRepeatPlan<HappyWanRecipe>(publicationSourceId!, controller.signal)
    void request.then(value => {
      if (controller.signal.aborted) return
      const saved = value.recipe
      if ((trendId ? value.trend_id !== trendId : value.source_feed_gen_id !== publicationSourceId)
        || !isHappyWanModel(saved.model) || (model && saved.model !== model)
        || !MODES.some(([mode]) => mode === saved.scenario) || !value.repeat_plan_hash
        || value.slots.some(slot => (slot.binding === 'choice' && !value.repeat_user_fields?.length) || slot.kind === 'link' || slot.kind === 'file')) {
        setPlanError('Рецепт недоступен. Откройте исходную публикацию заново.')
        return
      }
      // Only public output settings are read here. Fixed media and author
      // instructions are compiled on the server after explicit confirmation.
      setRecipe({
        ...initialHappyWanRecipe(saved.model), scenario: saved.scenario,
        resolution: saved.resolution, aspect_ratio: saved.aspect_ratio,
        duration: saved.duration, audio: saved.audio,
        ...(trendId ? { trend_id: trendId } : { source_feed_gen_id: publicationSourceId! }),
        repeat_plan_hash: value.repeat_plan_hash, repeat_replacements: {},
        ...(value.repeat_user_fields?.length ? { repeat_user_values: {} } : {}),
      })
      setPlan(value)
    }).catch(reason => {
      if (!controller.signal.aborted) setPlanError(wan3SafeError(reason, 'Повтор недоступен. Попробуйте снова или попросите автора перепубликовать тренд.'))
    })
    return () => controller.abort()
  }, [model, planRetry, publicationSourceId, repeat, trendId])
  const sourceMode = ['edit', 'extend'].includes(recipe.scenario)
  const onBusy = useCallback((delta: number) => setPending(n => Math.max(0, n + delta)), [])
  const onUploadIssue = useCallback((fieldId: string, blocked: boolean) => setUploadIssues(old => {
    if (Boolean(old[fieldId]) === blocked) return old
    const next = { ...old }
    if (blocked) next[fieldId] = true
    else delete next[fieldId]
    return next
  }), [])
  const patch = (change: Partial<HappyWanRecipe>) => {
    setRecipe(old => ({ ...old, ...change }))
    setApproved(null)
    setError('')
  }
  const selectMode = (mode: HappyWanScenario) => {
    if (repeat || locked || mode === recipe.scenario) return
    drafts.current[recipe.scenario] = recipe
    const next = drafts.current[mode] || {
      ...initialHappyWanRecipe(recipe.model, defaults), scenario: mode,
      prompt: recipe.prompt, resolution: recipe.resolution, audio: recipe.audio,
      aspect_ratio: mode === 'edit' || mode === 'extend' ? 'adaptive' as const : recipe.aspect_ratio,
      duration: mode === 'edit' ? -1 : recipe.duration,
    }
    setRecipe(next)
    setUploadIssues({})
    setApproved(null)
    setError('')
  }
  useEffect(() => {
    if (draftOnly || disabled || issue || working || attempted) {
      setQuoting(false)
      return
    }
    const controller = new AbortController()
    setQuoting(true)
    setQuoteError('')
    const timer = window.setTimeout(async () => {
      try {
        const value = await quoteHappyWan({ recipe, client_request_id: crypto.randomUUID() }, controller.signal)
        if (controller.signal.aborted || currentSnapshot.current !== snapshot) return
        if (!value.quote_hash || !Number.isFinite(value.reserve_cost) || value.reserve_cost < 0
            || (!value.admin_free && value.reserve_cost <= 0)) throw new Error('Invalid quote')
        setApproved({ snapshot, quote: value })
      } catch (reason) {
        if (controller.signal.aborted || currentSnapshot.current !== snapshot) return
        setApproved(null)
        if (repeat && reason instanceof Wan3PrimeApiError && reason.code === 'repeat_plan_changed') {
          setPlan(null)
          setPlanError('Варианты изменились. Откройте настройки повтора заново.')
        } else {
          setQuoteError(wan3SafeError(reason, 'Не удалось получить цену HappyWan.'))
        }
      } finally {
        if (!controller.signal.aborted) setQuoting(false)
      }
    }, 350)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [attempted, disabled, draftOnly, issue, quoteRefresh, recipe, repeat, snapshot, working])

  const launch = async () => {
    if (draftOnly || disabled || lock.current || working || quoting || issue || attempted || !quote
        || currentSnapshot.current !== snapshot || (!quote.admin_free && credits < quote.reserve_cost)) return
    lock.current = true
    setSending(true)
    setError('')
    setResult(null)
    try {
      frozen.current = { recipe, quote_hash: quote.quote_hash, client_request_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID() }
      setAttempted(true)
      const response = await generateHappyWan(frozen.current)
      setResult(response)
      await onQueued?.(response)
    } catch (reason) {
      if (reason instanceof Wan3PrimeApiError && ['stale_quote', 'missing_quote', 'insufficient_credits', 'missing_rate', 'repeat_plan_changed'].includes(reason.code)) {
        // The server explicitly rejected this request before accepting it.
        // Show the recalculated amount, but require a new deliberate click.
        frozen.current = null
        setAttempted(false)
        setApproved(null)
        if (repeat && reason.code === 'repeat_plan_changed') setPlanRetry(value => value + 1)
        setQuoteRefresh(value => value + 1)
        setError('Настройки или цена изменились. Проверьте сумму перед запуском.')
      } else {
        setError('Запуск пока не подтверждён. Проверьте историю: не запускайте видео повторно.')
      }
    } finally { setSending(false); lock.current = false }
  }
  const checkStatus = async () => {
    if (!result?.internal_task_id || !unknown || lock.current) return
    lock.current = true
    setSending(true)
    setError('')
    try {
      const confirmed = await fetchHappyWanStatus(result.internal_task_id)
      if (confirmed.internal_task_id !== result.internal_task_id) throw new Error('Unexpected task')
      const status = ['accepted', 'queued', 'processing', 'settlement_pending'].includes(confirmed.status) ? 'accepted'
        : ['done', 'completed'].includes(confirmed.status) ? 'done'
        : confirmed.status === 'failed' ? 'failed' : 'unknown'
      setResult({ ...result, status })
    } catch {
      setError('Не удалось проверить статус. Новая задача не отправлена.')
    } finally { setSending(false); lock.current = false }
  }
  const mediaProps = {
    disabled: locked, resetKey: recipe.scenario, blockFailedUploads: true, resumeOnTimeout: true, allowImport: !draftOnly && !repeat,
    onBusy, onUploadIssue, onError: setError,
  }
  if (repeat && !plan) return <section className={CARD}>
    {planError ? <><p role="alert">{planError}</p><Button type="button" onClick={() => setPlanRetry(n => n + 1)}>Повторить загрузку настроек</Button></>
      : <p role="status">Загружаю настройки повтора HappyWan…</p>}
  </section>
  return <div className={`min-w-0 space-y-4 ${!draftOnly && !repeat ? 'pb-[calc(6rem+env(safe-area-inset-bottom))]' : ''}`} data-testid="happywan-form">
    {modelSelector ? <fieldset className={CARD} disabled={working || unknown}><legend className="text-sm font-medium">Модель</legend>{modelSelector}</fieldset> : null}
    <section className={CARD}>
      <div className="flex items-start justify-between gap-2">
        <div><h3 className="font-serif text-lg font-semibold">{recipe.model === 'happywan_prime' ? 'HappyWan Prime' : 'HappyWan'}</h3>
          <p className="mt-1 text-xs text-muted-foreground">Видео из ваших материалов · KIE</p></div>
        {isAdmin ? <span className="rounded-full border border-cyan/30 px-2 py-1 text-[10px] text-cyan">Админ</span> : null}
      </div>
      {!repeat ? <div className="grid grid-cols-2 gap-2" aria-label="Сложность редактора">
        <Button type="button" size="sm" variant={!pro ? 'default' : 'outline'} disabled={locked} onClick={() => setPro(false)}>Быстрый старт</Button>
        <Button type="button" size="sm" variant={pro ? 'default' : 'outline'} disabled={locked} onClick={() => setPro(true)}>PRO</Button>
      </div> : null}
      <p className="text-xs leading-relaxed text-muted-foreground">Задача: {MODES.find(([mode]) => mode === recipe.scenario)?.[1]}. Добавьте материалы, опишите движение или изменения.</p>
      {pro ? <div className="grid grid-cols-2 gap-2 sm:grid-cols-3" aria-label="Режим HappyWan">
        {MODES.map(([mode, label]) => <button key={mode} type="button" disabled={locked} aria-pressed={recipe.scenario === mode} onClick={() => selectMode(mode)}
          className={`rounded-xl border px-3 py-2.5 text-left text-xs transition disabled:opacity-50 ${recipe.scenario === mode ? 'border-cyan/60 bg-cyan/10 text-foreground' : 'border-border/50 text-muted-foreground hover:bg-secondary'}`}>{label}</button>)}
      </div> : null}
    </section>
    {mediaMode ? <>
      <MediaField {...mediaProps} title="Фото" label="Добавить фото" prefix="Image" kind="image" limit={50} values={recipe.reference_image_urls} onChange={values => patch({ reference_image_urls: values })} hint="Указывайте Image1, Image2 в промпте." />
      <MediaField {...mediaProps} title={sourceMode ? 'Исходное видео' : 'Видео'} label="Добавить видео" prefix="Video" kind="video" limit={sourceMode ? 1 : 10} values={recipe.reference_video_urls} onChange={values => patch({ reference_video_urls: values })} hint="До 15 секунд на файл, суммарно до 45 секунд." />
      <MediaField {...mediaProps} title="Аудио" label="Добавить аудио" prefix="Audio" kind="audio" limit={10} values={recipe.reference_audio_urls} onChange={values => patch({ reference_audio_urls: values })} hint="Необязательно. До 15 секунд на файл." />
    </> : null}
    {!repeat && recipe.scenario === 'frames' ? <>
      <MediaField {...mediaProps} title="Начальный кадр" label="Загрузить первый кадр" prefix="Кадр " kind="image" limit={1} values={recipe.first_frame_url ? [recipe.first_frame_url] : []} onChange={values => patch({ first_frame_url: values[0] || null })} />
      <MediaField {...mediaProps} title="Конечный кадр" label="Загрузить последний кадр" prefix="Кадр " kind="image" limit={1} values={recipe.last_frame_url ? [recipe.last_frame_url] : []} onChange={values => patch({ last_frame_url: values[0] || null })} />
    </> : null}
    {repeatFields.length ? <fieldset disabled={locked} className={CARD}>
      <RepeatPersonalizationFields key={recipe.repeat_plan_hash} fields={repeatFields} values={recipe.repeat_user_values || {}}
        onChange={values => patch({ repeat_user_values: values })} />
    </fieldset> : null}
    {plan?.slots.map(slot => {
      if (slot.binding === 'choice') return null
      const label = slot.role === 'first_frame' ? 'Первый кадр' : slot.role === 'last_frame' ? 'Последний кадр'
        : slot.role === 'source_video' ? 'Исходное видео' : `${{ image: 'Фото', video: 'Видео', audio: 'Аудио', file: 'Файл', link: 'Ссылка' }[slot.kind]} ${slot.index + 1}`
      if (slot.binding === 'fixed') return <p key={slot.key} className={CARD}>{label}: материал автора</p>
      if (slot.kind !== 'image' && slot.kind !== 'video' && slot.kind !== 'audio') return null
      const url = recipe.repeat_replacements?.[slot.key]
      return <MediaField {...mediaProps} key={slot.key} title={label} label={`Загрузить: ${label}`} prefix={label + ' '}
        kind={slot.kind} limit={1} values={url ? [url] : []} onChange={values => {
          setRecipe(old => {
            const replacements = { ...old.repeat_replacements }
            if (values[0]) replacements[slot.key] = values[0]
            else delete replacements[slot.key]
            return { ...old, repeat_replacements: replacements }
          })
          setError('')
        }} />
    })}
    <section className={CARD}>
      <label className="text-sm font-semibold" htmlFor="happywan-prompt">{repeat ? 'Дополнительные изменения (необязательно)' : 'Что должно происходить?'}</label>
      <Textarea id="happywan-prompt" value={recipe.prompt} disabled={locked} maxLength={20000} onChange={event => patch({ prompt: event.target.value })} placeholder={repeat ? 'Инструкция автора уже сохранена' : 'Например: Image1 — плавно поверни камеру, сохрани лицо и одежду…'} rows={4} />
      <div className="grid grid-cols-3 gap-2" aria-label="Разрешение">
        {RESOLUTIONS.map(value => <Button key={value} type="button" size="sm" disabled={locked} variant={recipe.resolution === value ? 'default' : 'outline'} onClick={() => patch({ resolution: value })}>{value}</Button>)}
      </div>
      <label className="block space-y-1 text-sm">Длительность: {recipe.duration === -1 ? 'Auto' : recipe.duration + ' сек.'}
        <input aria-label="Длительность HappyWan" className="w-full" type="range" min={2} max={45} value={recipe.duration === -1 ? 5 : recipe.duration} disabled={locked || recipe.duration === -1} onChange={event => patch({ duration: Number(event.target.value) })} />
      </label>
      {pro || repeat || recipe.duration === -1 ? <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={recipe.duration === -1} disabled={locked || recipe.scenario === 'edit'} onChange={event => patch({ duration: event.target.checked ? -1 : 5 })} /> Автоматическая длительность</label> : null}
      <label className="block text-sm">Формат кадра
        <select className="mt-1 w-full rounded-lg border border-border bg-background p-2" value={recipe.aspect_ratio} disabled={locked || sourceMode} onChange={event => patch({ aspect_ratio: event.target.value as HappyWanRatio })}>
          {RATIOS.map(value => <option key={value} value={value}>{value === 'adaptive' ? 'Автоматически' : value}</option>)}
        </select>
      </label>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={recipe.audio} disabled={locked} onChange={event => patch({ audio: event.target.checked })} /> Генерировать звук</label>
      {pro ? <p className="text-xs text-muted-foreground">Формат MP4.</p> : null}
    </section>
    {!draftOnly ? <section className={CARD}>
      <p className="text-sm font-medium">{isAdmin ? "Администратор · без списания бананов" : "Баланс: " + credits + " 🍌"}</p>
      <p className="text-xs text-muted-foreground">Цена обновляется автоматически. Видео создаётся только после нажатия кнопки.</p>
      {!attempted && issue ? <p role="status" className="text-xs text-muted-foreground">{issue}</p> : null}
      {quote ? <><p className="text-sm font-medium">{quote.auto_duration ? "Максимальный резерв" : "Стоимость"}: {quote.reserve_cost} 🍌</p><p className="text-xs text-muted-foreground">{quote.settlement_notice}</p>{!quote.admin_free && credits < quote.reserve_cost ? <p role="alert" className="text-sm text-destructive">Недостаточно бананов.</p> : null}</> : null}
      {repeat && !disabled && !working && !attempted && !quoting && !issue && quote && !quote.tariff_missing ? (
        <GenerationFundingOffer cost={quote.reserve_cost} credits={credits} adminFree={isAdmin || quote.admin_free} />
      ) : null}
      {!attempted && quoting ? <p role="status" className="text-xs text-muted-foreground">Уточняю стоимость…</p> : null}
      {!attempted && !quoting && quoteError && !issue ? <>
        <p role="alert" className="break-words text-sm text-destructive">{quoteError}</p>
        <Button type="button" variant="outline" className="w-full" disabled={working} onClick={() => setQuoteRefresh(value => value + 1)}>Повторить запрос цены</Button>
      </> : null}
      {error ? <p role="alert" className="break-words text-sm text-destructive">{error}</p> : null}
      {result ? <div role="status" className="space-y-1 rounded-lg border border-border p-3 text-sm">
        <p>{result.status === 'failed' ? 'Генерация завершилась ошибкой.' : result.status === 'unknown' ? 'Запуск ещё не подтверждён.' : result.status === 'done' ? 'Видео готово.' : 'Видео принято в работу.'}</p>
        <code className="block break-all text-xs">{result.internal_task_id}</code>
        <p className="text-xs text-muted-foreground">Результат появится в истории и будет доставлен в Telegram.</p>
      </div> : null}
      {!attempted ? <Button type="button" className="w-full"
        disabled={Boolean(disabled || working || quoting || issue || !quote || (!quote.admin_free && credits < quote.reserve_cost))}
        onClick={() => void launch()}>Создать видео</Button> : null}
      {attempted && sending ? <p role="status" className="text-xs text-muted-foreground">Обрабатываю запрос…</p> : null}
      {unknown && result?.internal_task_id ? <Button type="button" variant="outline" className="w-full"
        disabled={working} onClick={() => void checkStatus()}>Проверить статус</Button> : null}
      {attempted && !unknown ? <Button type="button" variant="outline" className="w-full" disabled={working} onClick={() => {
        frozen.current = null; setAttempted(false); setResult(null); setApproved(null); setError('')
      }}>Новая генерация</Button> : null}
    </section> : error ? <p role="alert">{error}</p> : null}
  </div>
}
