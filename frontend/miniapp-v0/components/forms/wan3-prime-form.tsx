'use client'

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Wan3DurationSelect } from './wan3-duration-select'
import { GenerationFundingOffer } from '../generation-funding-offer'
import { RepeatPersonalizationFields, repeatValuesComplete } from './repeat-personalization-fields'
import { normalizeWan3ImageForRetry, Wan3ImagePreparationError } from '@/lib/wan3-image-normalize'
import {
  fetchWan3PrimeOwnerRecipe, fetchWan3PrimeRepeatPlan, fetchWan3PrimeTrendPlan, generateWan3Prime, importWan3PrimeReference,
  quoteWan3Prime, prepareWan3Image, uploadWan3PrimeReference, discardResumableWanReference, wan3SafeError, Wan3ImageReadError, Wan3PrimeApiError,
  type Wan3PrimeGenerateRequest, type Wan3PrimeGenerateResponse,
  type Wan3PrimeQuoteResponse, type Wan3PrimeRecipe, type Wan3PrimeScenario,
  type Wan3PrimeUploadKind, type Wan3PrimeRepeatPlan, type Wan3PrimeRepeatSlot,
} from '@/lib/wan3-prime-api'

const MODES: Array<[Wan3PrimeScenario, string]> = [
  ['text', 'По тексту'], ['first_frame', 'Первый кадр'], ['first_last', 'Первый и последний кадры'],
  ['reference', 'По референсам'], ['edit', 'Редактирование видео'], ['file', 'Из документа'], ['link', 'Из веб-страницы'],
]
const RATIOS = ['adaptive', '16:9', '4:3', '1:1', '3:4', '9:16'] as const
const ACCEPT = {
  image: '.jpg,.jpeg,.png,.bmp,.webp', video: '.mp4,.mov', audio: '.wav,.mp3',
  file: '.docx,.doc,.xlsx,.xls,.pptx,.ppt,.pdf,.txt,.key,.pages,.numbers,.md', link: '',
}
const CARD = 'min-w-0 space-y-3 rounded-2xl border border-border/50 bg-secondary/20 p-3 sm:p-4'
const SELECT = 'w-full min-w-0 rounded-lg border border-border bg-background p-2 text-sm'
function newId() { return crypto.randomUUID() }
function optionalSourceFor(recipe: Wan3PrimeRecipe): 'none' | 'file' | 'link' {
  return recipe.reference_file_urls?.length ? 'file' : recipe.reference_link_urls?.length ? 'link' : 'none'
}
function emptyRecipe(scenario: Wan3PrimeScenario = 'text', model: Wan3PrimeRecipe['model'] = 'wan_3_prime'): Wan3PrimeRecipe {
  return { model, scenario, prompt: '', resolution: '1080P', aspect_ratio: 'adaptive',
    duration: 5, audio: true, nsfw_checker: false, seed: null, first_frame_url: null, last_frame_url: null,
    reference_image_urls: [], reference_video_urls: [], reference_audio_urls: [], reference_file_urls: [], reference_link_urls: [] }
}
function repeatSlotTitle(slot: Wan3PrimeRepeatSlot): string {
  if (slot.role === 'first_frame') return 'Первый кадр'
  if (slot.role === 'last_frame') return 'Последний кадр'
  const prefix = { image: 'Фото ', video: 'Видео ', audio: 'Аудио ', file: 'Документ ', link: 'Страница ' }[slot.kind]
  return prefix + (slot.index + 1) + (slot.role === 'source_video' ? ' · исходное видео' : '')
}
function fileName(url: string) {
  try { return decodeURIComponent(new URL(url).pathname.split('/').pop() || 'Референс') } catch { return 'Референс' }
}
function recipeIssue(recipe: Wan3PrimeRecipe): string | null {
  const images = recipe.reference_image_urls || [], videos = recipe.reference_video_urls || [], audios = recipe.reference_audio_urls || []
  const files = recipe.reference_file_urls || [], links = recipe.reference_link_urls || []
  if (!recipe.source_feed_gen_id && !recipe.trend_id && ['text', 'edit'].includes(recipe.scenario) && !recipe.prompt.trim()) return 'Добавьте текст или инструкции изменения.'
  if (Array.from(recipe.prompt).length > 20000) return 'Максимальная длина инструкции — 20 000 символов.'
  if (recipe.duration !== -1 && (!Number.isInteger(recipe.duration) || recipe.duration < 2 || recipe.duration > 30)) return 'Выберите длительность 2–30 секунд или Auto.'
  if (recipe.seed != null && (!Number.isInteger(recipe.seed) || recipe.seed < 0 || recipe.seed > 2147483647)) return 'Укажите целое число от 0 до 2147483647 или оставьте поле пустым.'
  if (recipe.source_feed_gen_id || recipe.trend_id) return null // The server compiles the hidden recipe and validates each numbered replacement.
  if (images.length > 10 || videos.length > 5 || audios.length > 5 || files.length > 1 || links.length > 1) return 'Превышено число референсов Wan.'
  if ([...images, ...videos, ...audios, ...files, ...links].some(url => !url.trim())) return 'Добавьте исходное видео. Остальные выбранные файлы сохранены.'
  if (files.length && links.length) return 'Выберите документ или веб-страницу, не оба одновременно.'
  if (recipe.scenario === 'text' && (recipe.first_frame_url || recipe.last_frame_url || images.length || videos.length || audios.length || files.length || links.length)) return 'Текстовый режим не использует скрытые референсы.'
  if (['first_frame', 'first_last'].includes(recipe.scenario)) {
    if (!recipe.first_frame_url) return 'Загрузите первый кадр.'
    if (recipe.scenario === 'first_last' && !recipe.last_frame_url) return 'Загрузите последний кадр.'
    if (images.length || videos.length || audios.length || files.length || links.length) return 'Кадры не совмещаются с референсами.'
  }
  if (recipe.scenario === 'edit' && !videos[0]) return 'Загрузите исходное видео.'
  if (recipe.scenario === 'reference' && !images.length && !videos.length && !audios.length && !files.length && !links.length) return 'Добавьте хотя бы один референс.'
  if (recipe.scenario === 'file' && !files.length) return 'Загрузите документ.'
  if (recipe.scenario === 'link' && !links.length) return 'Добавьте публичную веб-страницу.'
  return null
}

interface MediaFieldProps {
  title: string; label: string; prefix: string; kind: Wan3PrimeUploadKind | 'link'; values: string[]
  limit: number; offset?: number; disabled?: boolean; hint?: string; resetKey: string; resetRecipe?: Wan3PrimeRecipe | null
  allowImport?: boolean; blockFailedUploads?: boolean; resumeOnTimeout?: boolean
  onUploadIssue: (fieldId: string, blocked: boolean) => void
  onChange: (values: string[]) => void; onBusy: (delta: number) => void; onError: (message: string) => void
}
function discardPausedReferences(files: File[]): void {
  for (const file of files) {
    // Cleanup can overlap an in-flight abort or a navigation. The client
    // releases only the matching signed owner's upload; server expiry remains.
    void discardResumableWanReference(file).catch(() => {})
  }
}

export function MediaField({ title, label, prefix, kind, values, limit, offset = 1, disabled, hint, resetKey, resetRecipe, allowImport = true, blockFailedUploads = false, resumeOnTimeout = false, onChange, onBusy, onError, onUploadIssue }: MediaFieldProps) {
  const fieldId = useId()
  const [external, setExternal] = useState('')
  const [names, setNames] = useState<Record<string, string>>({})
  const [progress, setProgress] = useState('')
  const [fieldError, setFieldError] = useState('')
  const [retryFiles, setRetryFiles] = useState<File[]>([])
  const [needsFreshImage, setNeedsFreshImage] = useState(false)
  const blocked = Boolean(fieldError || retryFiles.length)
  useEffect(() => () => onUploadIssue(fieldId, false), [fieldId, onUploadIssue])
  const input = useRef<HTMLInputElement | null>(null)
  const lock = useRef(false)
  const active = useRef<AbortController | null>(null)
  const pausedFiles = useRef<File[]>([])
  const lifecycleEpoch = useRef(0)
  useEffect(() => {
    setFieldError(''); setRetryFiles([]); setNeedsFreshImage(false); setProgress(''); setExternal(''); onUploadIssue(fieldId, false)
    return () => {
      lifecycleEpoch.current += 1
      const previous = active.current; active.current = null; previous?.abort()
      if (resumeOnTimeout) discardPausedReferences(pausedFiles.current)
      pausedFiles.current = []
    }
  }, [resetKey, resetRecipe, fieldId, onUploadIssue, resumeOnTimeout])
  const fail = (message: string) => { onUploadIssue(fieldId, true); setFieldError(message); onError(message) }
  const uploadReference: typeof uploadWan3PrimeReference = resumeOnTimeout
    ? (fileKind, file, signal, progress) => uploadWan3PrimeReference(fileKind, file, signal, progress, { resumeOnTimeout: true })
    : uploadWan3PrimeReference
  const upload = async (files: File[], retry = false) => {
    if (!files.length || lock.current || disabled || (blockFailedUploads && retryFiles.length > 0 && !retry)) return
    if (files.length + values.length > limit) { setRetryFiles([]); fail(`Можно добавить максимум ${limit}. Выбранные файлы не загружены.`); return }
    const controller = new AbortController(); active.current = controller
    lock.current = true; onBusy(1); onUploadIssue(fieldId, false); setFieldError(''); setRetryFiles([]); setNeedsFreshImage(false); onError('')
    let next = [...values]
    let index = 0
    let preparing = kind === 'image'
    try {
      if (preparing) {
        setProgress('Подготавливаю «' + files[0].name + '»…')
        // Start every native picker read in the selection event, before the
        // first network await. Keep owned bytes for JPEG recovery/manual retry.
        await Promise.all(files.map((file, position) => prepareWan3Image(file, controller.signal)
          .then(prepared => { files[position] = prepared })))
        preparing = false
      }
      for (; index < files.length; index += 1) {
        const file = files[index]
        const caption = `«${file.name}» (${index + 1}/${files.length})`
        setProgress(`Загружаю ${caption}…`)
        const progress = (uploaded: number, total: number) => {
          if (!controller.signal.aborted && active.current === controller) {
            setProgress(uploaded === total ? 'Проверяю ' + caption + '…' : 'Загружаю ' + caption + ': ' + Math.floor(uploaded / total * 100) + '%')
          }
        }
        let stored
        try {
          stored = await uploadReference(kind as Wan3PrimeUploadKind, file, controller.signal, progress)
        } catch (error) {
          // If complete rejected the original photo, releaseUpload has already
          // cancelled its owned session. Retry once using a local JPEG export.
          if (kind !== 'image' || !(error instanceof Wan3PrimeApiError)
            || error.status !== 400 || error.code !== 'validation_error' || controller.signal.aborted) throw error
          setProgress('Подготавливаю совместимый JPEG из ' + caption + '…')
          const normalized = await normalizeWan3ImageForRetry(file, controller.signal)
          if (controller.signal.aborted || active.current !== controller) return
          if (resumeOnTimeout) files[index] = normalized
          stored = await uploadReference('image', normalized, controller.signal, progress)
        }
        if (controller.signal.aborted || active.current !== controller) return
        next = [...next, stored.url]
        setNames(old => ({ ...old, [stored.url]: file.name }))
        onChange(next)
      }
      pausedFiles.current = []
      if (input.current) input.current.value = ''
    } catch (error) {
      const remaining = files.slice(index)
      if (active.current === controller) {
        if (preparing) controller.abort()
        const unreadablePickerFile = kind === 'image' && error instanceof Wan3ImageReadError
        // Retrying an expired iOS picker handle cannot work. Require a new
        // selection rather than retaining the inaccessible original File.
        const retryable = unreadablePickerFile ? [] : remaining
        if (resumeOnTimeout) pausedFiles.current = retryable
        setRetryFiles(retryable)
        setNeedsFreshImage(unreadablePickerFile)
        if (unreadablePickerFile && input.current) input.current.value = ''
        const imageRejected = kind === 'image' && (
          error instanceof Wan3ImagePreparationError ||
          (error instanceof Wan3PrimeApiError && error.status === 400 && error.code === 'validation_error')
        )
        const reason = imageRejected
          ? 'Фото не прошло проверку даже после преобразования. Сохраните его как обычный JPEG или PNG и попробуйте снова.'
          : wan3SafeError(error, 'Не удалось загрузить файл. Повторите загрузку.')
        fail((preparing ? 'Выбранные фото' : '«' + files[index].name + '»') + ': ' + reason)
      } else if (resumeOnTimeout) discardPausedReferences(remaining)
    } finally { if (active.current === controller) { active.current = null; setProgress('') }; lock.current = false; onBusy(-1) }
  }
  const discardFailed = async () => {
    if (lock.current || disabled) return
    const epoch = lifecycleEpoch.current
    lock.current = true
    if (resumeOnTimeout) onBusy(1)
    try {
      if (resumeOnTimeout) for (const file of retryFiles) await discardResumableWanReference(file)
      if (lifecycleEpoch.current !== epoch) return
      pausedFiles.current = []
      setRetryFiles([]); setNeedsFreshImage(false); setFieldError(''); onUploadIssue(fieldId, false); onError('')
    } catch (error) {
      if (lifecycleEpoch.current === epoch) fail(wan3SafeError(error, 'Не удалось отменить незавершённую загрузку.'))
    } finally { lock.current = false; if (resumeOnTimeout) onBusy(-1) }
  }
  const importUrl = async () => {
    if (lock.current || disabled || !external.trim()) return
    if (values.length >= limit) { fail(`Сначала удалите один из ${limit} референсов.`); return }
    const controller = new AbortController(); active.current = controller
    lock.current = true; onBusy(1); onUploadIssue(fieldId, false); setFieldError(''); setRetryFiles([]); setNeedsFreshImage(false); onError(''); setProgress('Проверяю и импортирую ссылку…')
    try {
      const stored = await importWan3PrimeReference(kind, external.trim(), controller.signal)
      if (controller.signal.aborted || active.current !== controller) return
      onChange([...values, stored.url]); setExternal('')
      setNames(old => ({ ...old, [stored.url]: stored.filename || (kind === 'link' ? new URL(stored.url).hostname : fileName(stored.url)) }))
    } catch (error) {
      if (active.current === controller) fail(controller.signal.aborted ? 'Импорт отменён. Ссылка сохранена для повтора.' : wan3SafeError(error, 'Не удалось проверить ссылку.'))
    } finally { if (active.current === controller) { active.current = null; setProgress('') }; lock.current = false; onBusy(-1) }
  }
  return <section className={CARD} aria-label={title}>
    <div className="flex items-center justify-between gap-2"><h4 className="text-sm font-semibold">{title}</h4><span className="text-xs text-muted-foreground">{values.length}/{limit}</span></div>
    {hint ? <p className="text-xs leading-relaxed text-muted-foreground">{hint}</p> : null}
    {values.map((url, index) => <div key={`${index}-${url}`} className="flex min-w-0 items-center gap-2 rounded-lg border border-border/40 p-2 text-xs">
      <span className="shrink-0 font-medium">{prefix}{offset + index}</span>
      <span className="min-w-0 flex-1 break-all">{names[url] || fileName(url)}</span>
      <button type="button" disabled={disabled} aria-label={`Удалить ${prefix}${offset + index}`} onClick={() => onChange(values.filter((_, i) => i !== index))} className="shrink-0 rounded px-2 py-1 hover:bg-secondary disabled:opacity-40">×</button>
    </div>)}
    {kind !== 'link' ? <label className="block space-y-1 text-xs">
      <span>{label}</span><input ref={input} type="file" aria-label={label} accept={ACCEPT[kind]} multiple={limit > 1} disabled={disabled || (blockFailedUploads && retryFiles.length > 0) || values.length >= limit}
        className="block w-full min-w-0 text-xs file:mr-2 file:rounded-lg file:border-0 file:bg-secondary file:px-3 file:py-2 file:text-foreground"
        onClick={event => { event.currentTarget.value = '' }}
        onChange={event => { void upload(Array.from(event.target.files || [])) }} />
    </label> : null}
    {progress ? <div className="space-y-1">
      <p role="status" className="break-words text-xs">{progress}</p>
      <Button type="button" variant="outline" size="sm" disabled={active.current?.signal.aborted} onClick={() => {
        active.current?.abort(); setProgress('Отменяю загрузку и освобождаю место…')
      }}>Отменить загрузку</Button>
    </div> : null}
    {fieldError ? <p role="alert" className="break-words text-xs text-destructive">{fieldError}</p> : null}
    {needsFreshImage ? <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => input.current?.click()}>Выбрать фото заново</Button> : null}
    {retryFiles.length ? <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => { void upload(retryFiles, true) }}>Повторить загрузку</Button> : null}
    {blockFailedUploads && blocked ? <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => { void discardFailed() }}>Удалить незагруженные файлы</Button> : null}
    {allowImport ? <details className="text-xs"><summary className="cursor-pointer py-1 text-muted-foreground">{kind === 'link' ? 'Добавить адрес страницы' : 'Импортировать по ссылке'}</summary>
      <div className="mt-2 flex min-w-0 gap-2"><Input aria-label={`Ссылка: ${title}`} value={external} onChange={e => setExternal(e.target.value)} placeholder="https://…" disabled={disabled} className="min-w-0 text-xs" />
        <Button type="button" variant="outline" size="sm" disabled={disabled || (blockFailedUploads && retryFiles.length > 0) || !external.trim()} onClick={() => { void importUrl() }}>Добавить</Button></div>
    </details> : null}
  </section>
}

export interface Wan3DraftState { recipe: Wan3PrimeRecipe; issue: string | null; busy: boolean }

interface Wan3PrimeFormProps {
  draftOnly?: boolean
  onDraftChange?: (draft: Wan3DraftState) => void
  model?: Wan3PrimeRecipe['model']
  credits: number; isAdmin?: boolean; modelSelector?: ReactNode; initialRecipe?: Wan3PrimeRecipe | null
  ownerTaskId?: string | null; publicationSourceId?: number | null; trendId?: number | null; disabledReason?: string
  previewPriceHint?: string | null
  onQueued?: (result: Wan3PrimeGenerateResponse) => void | Promise<void>
}
export function Wan3PrimeForm(props: Wan3PrimeFormProps) {
  const model = props.model || props.initialRecipe?.model || 'wan_3_prime'
  const initialRecipe = props.initialRecipe?.model === model ? props.initialRecipe : undefined
  // Source/model navigation creates a fresh privacy boundary. A same-source
  // recipe restore is handled inside the session so an unknown launch retains
  // its frozen request and idempotency key.
  const effectiveTrend = props.trendId || initialRecipe?.trend_id || null
  const effectiveFeed = props.publicationSourceId || initialRecipe?.source_feed_gen_id || null
  const source = effectiveTrend ? ['trend', effectiveTrend] : effectiveFeed ? ['feed', effectiveFeed] : null
  const session = JSON.stringify([model, props.ownerTaskId, source, props.draftOnly])
  return <Wan3PrimeFormSession key={session} {...props} model={model} expectedModel={props.model} initialRecipe={initialRecipe} />
}

function Wan3PrimeFormSession({ draftOnly = false, onDraftChange, expectedModel, model = 'wan_3_prime', credits, isAdmin = false, modelSelector, initialRecipe, ownerTaskId, publicationSourceId, trendId: selectedTrendId, previewPriceHint, disabledReason: externalDisabledReason, onQueued }: Wan3PrimeFormProps & { expectedModel?: Wan3PrimeRecipe['model'] }) {
  const disabledReason = externalDisabledReason || ''
  const [recipe, setRecipe] = useState<Wan3PrimeRecipe>(() => initialRecipe ? { ...emptyRecipe('text', model), ...initialRecipe } : emptyRecipe('text', model))
  const drafts = useRef<Partial<Record<Wan3PrimeScenario, Wan3PrimeRecipe>>>({})
  const restoredRecipe = useRef(initialRecipe)
  const [requestId, setRequestId] = useState(newId)
  const [pending, setPending] = useState(0)
  const [uploadIssues, setUploadIssues] = useState<Record<string, boolean>>({})
  const onUploadIssue = useCallback((fieldId: string, blocked: boolean) => {
    setUploadIssues(old => {
      if (Boolean(old[fieldId]) === blocked) return old
      const next = { ...old }
      if (blocked) next[fieldId] = true
      else delete next[fieldId]
      return next
    })
  }, [])
  const [recipeLoading, setRecipeLoading] = useState(false)
  const [ownerReady, setOwnerReady] = useState(false)
  const [ownerError, setOwnerError] = useState('')
  const [ownerRetry, setOwnerRetry] = useState(0)
  const [planLoading, setPlanLoading] = useState(false)
  const [planError, setPlanError] = useState('')
  const [planRetry, setPlanRetry] = useState(0)
  const [repeatPlan, setRepeatPlan] = useState<Wan3PrimeRepeatPlan | null>(null)
  const feedSourceId = publicationSourceId || recipe.source_feed_gen_id || null
  const trendId = selectedTrendId || recipe.trend_id || null
  const sourceId = trendId || feedSourceId
  const repeatKey = trendId ? `trend:${trendId}` : feedSourceId ? `feed:${feedSourceId}` : null
  const [quoting, setQuoting] = useState(false)
  const [sending, setSending] = useState(false)
  const [attempted, setAttempted] = useState(false)
  const [quoteState, setQuoteState] = useState<{ snapshot: string; quote: Wan3PrimeQuoteResponse } | null>(null)
  const [maxOutputDuration, setMaxOutputDuration] = useState(30)
  const [error, setError] = useState('')
  const [result, setResult] = useState<Wan3PrimeGenerateResponse | null>(null)
  const frozenRequest = useRef<Wan3PrimeGenerateRequest | null>(null)
  const submitLock = useRef(false)
  const snapshot = JSON.stringify(recipe)
  const currentSnapshot = useRef(snapshot); currentSnapshot.current = snapshot
  const approved = quoteState?.snapshot === snapshot ? quoteState.quote : null
  const missingRepeatInput = Boolean(sourceId && (!repeatPlan || (trendId ? repeatPlan.trend_id !== trendId : repeatPlan.source_feed_gen_id !== feedSourceId) ||
    repeatPlan.slots.some(slot => slot.binding === 'upload' && !recipe.repeat_replacements?.[slot.key])))
  const draftIssue = draftOnly && (recipe.scenario === 'link' || recipe.reference_link_urls?.length || recipe.source_feed_gen_id || recipe.trend_id) ? 'В ручном тренде доступны собственные файлы без ссылок и чужих рецептов.' : null
  const uploadIssue = draftOnly && Object.values(uploadIssues).some(Boolean) ? 'Повторите загрузку или удалите незагруженные файлы.' : null
  const repeatFields = repeatPlan?.repeat_user_fields || []
  const personalizationIssue = !repeatValuesComplete(repeatFields, recipe.repeat_user_values || {})
    ? 'Выберите значения параметров повтора.' : null
  const issue = draftIssue || uploadIssue || personalizationIssue || (missingRepeatInput ? 'Загрузите материалы для каждого заменяемого места.' : recipeIssue(recipe))
  const working = pending > 0 || recipeLoading || planLoading || quoting || sending
  const locked = working || attempted || Boolean(disabledReason)
  const isFrames = !sourceId && (recipe.scenario === 'first_frame' || recipe.scenario === 'first_last')
  const isReferences = !sourceId && ['reference', 'edit', 'file', 'link'].includes(recipe.scenario)
  const [extraSource, setExtraSource] = useState<'none' | 'file' | 'link'>(() => optionalSourceFor(recipe))
  const onBusy = (delta: number) => setPending(n => Math.max(0, n + delta))
  const patch = (value: Partial<Wan3PrimeRecipe>) => {
    if (Object.prototype.hasOwnProperty.call(value, 'reference_video_urls')) setMaxOutputDuration(30)
    setRecipe(old => ({ ...old, ...value }))
    setError('')
  }
  const applyDurationLimit = useCallback((quoteError: unknown): boolean => {
    if (!(quoteError instanceof Wan3PrimeApiError) || quoteError.code !== 'duration_total') return false
    const maximum = quoteError.details?.max_output_duration_seconds
    if (typeof maximum !== 'number' || !Number.isInteger(maximum) || maximum < 2 || maximum > 30) return false
    setMaxOutputDuration(maximum)
    setRecipe(old => old.duration === -1 ? old : { ...old, duration: Math.min(old.duration, maximum) })
    setQuoteState(null)
    setError('Для выбранных исходных видео длительность результата ограничена ' + maximum
      + ' секундами. Настройка скорректирована; стоимость пересчитывается.')
    return true
  }, [])
  const applyDurationLimitFromQuote = useCallback((quote: Wan3PrimeQuoteResponse) => {
    const sourceSeconds = quote.source_video_duration_seconds
    if (!Number.isFinite(sourceSeconds)) return
    const maximum = Math.max(2, Math.min(30, Math.floor(30 - sourceSeconds)))
    setMaxOutputDuration(maximum)
    setRecipe(old => old.duration === -1 ? old : { ...old, duration: Math.min(old.duration, maximum) })
  }, [])
  const videoReferencesKey = JSON.stringify(recipe.reference_video_urls || [])
  useEffect(() => { setMaxOutputDuration(30) }, [videoReferencesKey])

  useEffect(() => {
    if (draftOnly || !ownerTaskId) { setRecipeLoading(false); return }
    const abort = new AbortController()
    setRecipeLoading(true); setOwnerReady(false); setOwnerError('')
    void fetchWan3PrimeOwnerRecipe(ownerTaskId, abort.signal).then(value => {
      if (abort.signal.aborted) return
      if (expectedModel && value.recipe.model !== expectedModel) {
        setOwnerError('Настройки относятся к другой модели Wan. Откройте исходную задачу заново.'); return
      }
      setOwnerReady(true)
      if (!abort.signal.aborted) { setRecipe({ ...emptyRecipe('text', model), ...value.recipe }); setExtraSource(optionalSourceFor(value.recipe)); setQuoteState(null); setAttempted(false); setResult(null); frozenRequest.current = null; setRequestId(newId()) }
    }).catch(error => { if (!abort.signal.aborted) setOwnerError(wan3SafeError(error, 'Не удалось восстановить собственную задачу. Повторите загрузку настроек.')) })
      .finally(() => { if (!abort.signal.aborted) setRecipeLoading(false) })
    return () => abort.abort()
  }, [ownerTaskId, model, expectedModel, draftOnly, ownerRetry])

  useEffect(() => {
    if (restoredRecipe.current === initialRecipe) return
    restoredRecipe.current = initialRecipe
    // A new object denotes an explicit restore, including equal content.
    // After launch, keep the exact request until its outcome is known.
    if (!attempted) {
      drafts.current = {}
      const restored = { ...emptyRecipe('text', model), ...initialRecipe }
      setRecipe(restored)
      setExtraSource(optionalSourceFor(restored))
      setQuoteState(null); setError('')
    }
  }, [initialRecipe, model, attempted])
  useEffect(() => {
    if (draftOnly || !sourceId) { setRepeatPlan(null); setPlanLoading(false); return }
    const abort = new AbortController()
    setPlanLoading(true); setRepeatPlan(null); setPlanError(''); setQuoteState(null)
    void (trendId ? fetchWan3PrimeTrendPlan(trendId, abort.signal) : fetchWan3PrimeRepeatPlan(sourceId, abort.signal)).then(plan => {
      if (abort.signal.aborted) return
      if (expectedModel && plan.recipe.model !== expectedModel) {
        setPlanError('Рецепт относится к другой модели Wan. Откройте тренд заново.'); return
      }
      setRepeatPlan(plan)
      setRecipe(old => {
        const sameSource = trendId ? old.trend_id === trendId : old.source_feed_gen_id === sourceId
        const settings = sameSource ? { resolution: old.resolution, aspect_ratio: old.aspect_ratio,
          duration: old.duration, seed: old.seed, audio: old.audio, nsfw_checker: old.nsfw_checker } : {}
        return { ...emptyRecipe(plan.recipe.scenario, plan.recipe.model), ...plan.recipe, ...settings,
          prompt: sameSource ? old.prompt : '',
          ...(trendId ? { trend_id: trendId } : { source_feed_gen_id: sourceId }), repeat_plan_hash: plan.repeat_plan_hash,
          repeat_replacements: sameSource ? old.repeat_replacements || {} : {},
          ...(plan.repeat_user_fields?.length ? {
            repeat_user_values: sameSource ? old.repeat_user_values || {} : {},
          } : {}),
        }
      })
      setQuoteState(null)
    }).catch(error => { if (!abort.signal.aborted) setPlanError(wan3SafeError(error, error instanceof Wan3PrimeApiError && error.status === 404 ? (trendId ? 'Тренд недоступен для повтора. Попросите автора опубликовать его заново.' : 'Публикация больше недоступна. Откройте другую опубликованную работу.') : 'Не удалось подготовить повтор. Попробуйте ещё раз.')) })
      .finally(() => { if (!abort.signal.aborted) setPlanLoading(false) })
    return () => abort.abort()
  }, [repeatKey, sourceId, trendId, expectedModel, planRetry, draftOnly])

  const selectMode = (mode: Wan3PrimeScenario) => {
    if (locked || sourceId) return
    if (!draftOnly) drafts.current[recipe.scenario] = recipe
    const next = (!draftOnly && drafts.current[mode]) || { ...emptyRecipe(mode, recipe.model), prompt: recipe.prompt, resolution: recipe.resolution,
      aspect_ratio: recipe.aspect_ratio, duration: recipe.duration, seed: recipe.seed, audio: recipe.audio, nsfw_checker: recipe.nsfw_checker }
    setRecipe(next); setQuoteState(null); setError('')
    setExtraSource(optionalSourceFor(next))
  }
  useEffect(() => {
    if (draftOnly || (ownerTaskId && !ownerReady) || attempted || pending > 0 || recipeLoading || planLoading || issue || disabledReason) return
    const abort = new AbortController()
    const key = snapshot
    const timer = setTimeout(() => {
      setQuoting(true)
      void quoteWan3Prime({ recipe: JSON.parse(key), client_request_id: requestId }, abort.signal)
        .then(value => {
          if (!value.quote_hash || !Number.isFinite(value.reserve_cost) || value.reserve_cost < 0) throw new Error('Сервер не подтвердил стоимость.')
          if (!abort.signal.aborted && currentSnapshot.current === key) {
            applyDurationLimitFromQuote(value)
            setQuoteState({ snapshot: key, quote: value })
            setError('')
          }
        })
        .catch(error => {
          if (!abort.signal.aborted && currentSnapshot.current === key
            && !applyDurationLimit(error)) {
            setError(wan3SafeError(error, 'Не удалось рассчитать стоимость. Повторите расчёт.'))
          }
        })
        .finally(() => { if (!abort.signal.aborted) setQuoting(false) })
    }, 350)
    return () => { clearTimeout(timer); abort.abort(); setQuoting(false) }
  }, [snapshot, requestId, attempted, pending, recipeLoading, planLoading, issue, disabledReason, draftOnly, ownerTaskId, ownerReady, applyDurationLimit, applyDurationLimitFromQuote])

  const calculate = async () => {
    if (draftOnly || working || attempted || issue || disabledReason) return
    const key = snapshot; setQuoting(true); setError('')
    try {
      const value = await quoteWan3Prime({ recipe, client_request_id: requestId })
      if (!value.quote_hash || !Number.isFinite(value.reserve_cost) || value.reserve_cost < 0) throw new Error('Сервер не подтвердил стоимость. Повторите расчёт.')
      if (currentSnapshot.current === key) {
        applyDurationLimitFromQuote(value)
        setQuoteState({ snapshot: key, quote: value })
        setError('')
      }
    } catch (error) {
      if (currentSnapshot.current === key
        && !applyDurationLimit(error)) {
        setError(wan3SafeError(error, 'Не удалось рассчитать стоимость. Повторите расчёт.'))
      }
    }
    finally { setQuoting(false) }
  }
  const launch = async () => {
    if (draftOnly || submitLock.current || working || disabledReason || (!frozenRequest.current && (!approved || issue))) return
    if (!frozenRequest.current) frozenRequest.current = { recipe, client_request_id: requestId, idempotency_key: requestId, quote_hash: approved!.quote_hash }
    submitLock.current = true; setSending(true); setAttempted(true); setError('')
    try {
      const value = await generateWan3Prime(frozenRequest.current)
      setResult(value)
      try { await onQueued?.({ ...value, model: value.model || frozenRequest.current?.recipe.model || recipe.model }) } catch { /* Accepted work stays accepted if history refresh fails. */ }
    } catch (error) {
      const code = error && typeof error === 'object' && 'code' in error ? String(error.code) : ''
      if (['stale_quote', 'validation_error', 'missing_rate', 'insufficient_credits'].includes(code)) {
        setAttempted(false); frozenRequest.current = null; setQuoteState(null)
        setError(wan3SafeError(error, 'Обновите расчёт перед запуском.'))
      } else setError('Не удалось подтвердить запуск. Не создавайте новую задачу: кнопка «Проверить запуск» повторит запрос с тем же идентификатором без повторного списания.')
    } finally { submitLock.current = false; setSending(false) }
  }
  const startNew = () => {
    if (!result || result.status === 'unknown') return
    setRequestId(newId()); setAttempted(false); frozenRequest.current = null; setResult(null); setQuoteState(null); setError('')
  }
  useEffect(() => {
    if (draftOnly) onDraftChange?.({ recipe, issue, busy: pending > 0 })
  }, [draftOnly, onDraftChange, recipe, issue, pending])

  const mediaProps = { disabled: locked, allowImport: !draftOnly, blockFailedUploads: draftOnly, onBusy, onError: setError, onUploadIssue,
    resetKey: JSON.stringify([ownerTaskId, repeatKey, recipe.scenario]), resetRecipe: initialRecipe }
  const videos = recipe.reference_video_urls || []
  const unknown = attempted && (!result || result.status === 'unknown')
  if (!draftOnly && sourceId && (!repeatPlan || (trendId ? repeatPlan.trend_id !== trendId : repeatPlan.source_feed_gen_id !== feedSourceId))) {
    return <section className={CARD} aria-label="Подготовка повтора">
      <h3 className="text-sm font-semibold">Повтор публикации Wan</h3>
      {planError ? <><p role="alert" className="text-sm text-destructive">{planError}</p>
        <Button type="button" disabled={planLoading} onClick={() => setPlanRetry(n => n + 1)}>Попробовать ещё раз</Button></>
        : <p role="status">Подготавливаю повтор…</p>}
    </section>
  }
  if (!draftOnly && ownerTaskId && !ownerReady) return <section className={CARD} aria-label="Настройки задачи Wan">
    {ownerError ? <><p role="alert" className="text-sm text-destructive">{ownerError}</p>
      <Button type="button" disabled={recipeLoading} onClick={() => setOwnerRetry(n => n + 1)}>Повторить загрузку настроек</Button></>
      : <p role="status">Загружаю настройки задачи…</p>}
  </section>
  return <div className={draftOnly ? 'min-w-0 space-y-4' : 'min-w-0 space-y-4 pb-[calc(6rem+env(safe-area-inset-bottom))]'} data-testid="wan3-prime-form">
    {modelSelector ? <section className={CARD}><h3 className="text-sm font-medium">Модель</h3>{modelSelector}</section> : null}
    <section className={CARD}>
      <div><h3 className="font-serif text-lg font-semibold">{recipe.model === 'wan_3' ? 'Wan 3.0 Video' : 'Wan 3.0 Video Prime'}</h3><p className="mt-1 text-xs text-muted-foreground">{draftOnly ? 'Настройте тренд. При смене режима выбранные файлы удаляются из формы.' : 'Выберите задачу. Черновики каждого режима сохраняются при переключении.'}</p></div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3" aria-label="Режим Wan">
        {MODES.filter(([mode]) => !draftOnly || mode !== 'link').map(([mode, label]) => <button type="button" key={mode} disabled={locked || Boolean(sourceId)} aria-pressed={recipe.scenario === mode} onClick={() => selectMode(mode)}
          className={`rounded-xl border px-3 py-2.5 text-left text-xs transition disabled:opacity-50 ${recipe.scenario === mode ? 'border-cyan/60 bg-cyan/10 text-foreground' : 'border-border/50 text-muted-foreground hover:bg-secondary'}`}>{label}</button>)}
      </div>
      {recipe.scenario === 'edit' ? <p className="rounded-lg border border-cyan/20 bg-cyan/5 p-3 text-xs leading-relaxed">Загрузите видео для редактирования. Опишите, что изменить и что сохранить. Фото и дополнительные видео помогут передать нужные детали.</p> : null}
    </section>
    {sourceId ? <section className={CARD} aria-label="Материалы для повтора">
      <h3 className="text-sm font-semibold">Повтор публикации Wan</h3>
      <p className="text-xs text-muted-foreground">Выберите готовые детали отдельно. Загрузите свои файлы только в свободные места; варианты автора не требуют повторной загрузки.</p>
      {planLoading ? <p role="status">Проверяю разрешения…</p> : null}
      {repeatPlan?.slots.map(slot => slot.binding === 'choice' ? null : slot.binding === 'fixed'
        ? <p key={slot.key} className="rounded-lg border border-border p-3 text-xs">{repeatSlotTitle(slot)} · материал автора, подставится при запуске</p>
        : <MediaField key={slot.key} {...mediaProps} title={repeatSlotTitle(slot)} label={`Загрузить ${repeatSlotTitle(slot)}`}
            kind={slot.kind} limit={1} prefix={repeatSlotTitle(slot) + ' '} offset={1}
            values={recipe.repeat_replacements?.[slot.key] ? [recipe.repeat_replacements[slot.key]] : []}
            onChange={urls => setRecipe(old => { const replacements = { ...old.repeat_replacements }; if (urls[0]) replacements[slot.key] = urls[0]; else delete replacements[slot.key]; return { ...old, repeat_replacements: replacements } })} />)}
    </section> : null}
    {repeatFields.length ? <fieldset disabled={locked}>
      <RepeatPersonalizationFields key={repeatKey} fields={repeatFields} values={recipe.repeat_user_values || {}}
        onChange={values => patch({ repeat_user_values: values })} />
    </fieldset> : null}
    {isFrames ? <div className="grid min-w-0 gap-3 sm:grid-cols-2">
      <MediaField {...mediaProps} title="Первый кадр" label="Загрузить первый кадр" prefix="Кадр " kind="image" limit={1} values={recipe.first_frame_url ? [recipe.first_frame_url] : []} onChange={urls => patch({ first_frame_url: urls[0] || null })} hint="JPEG, PNG без прозрачности, BMP или WEBP. До 20 MB." />
      {recipe.scenario === 'first_last' ? <MediaField {...mediaProps} title="Последний кадр" label="Загрузить последний кадр" prefix="Кадр " offset={2} kind="image" limit={1} values={recipe.last_frame_url ? [recipe.last_frame_url] : []} onChange={urls => patch({ last_frame_url: urls[0] || null })} /> : null}
    </div> : null}
    {isReferences ? <div className="min-w-0 space-y-3">
      {recipe.scenario === 'edit' ? <MediaField {...mediaProps} title="Исходное видео" label="Загрузить исходное видео" prefix="Видео " kind="video" limit={1} values={videos[0] ? [videos[0]] : []}
        onChange={urls => patch({ reference_video_urls: urls[0] ? [urls[0], ...videos.slice(1)] : videos.length > 1 ? ['', ...videos.slice(1)] : [] })} hint="Видео от 1 до 15 секунд, до 100 МБ. Для замены исходного видео загрузите новый файл." /> : null}
      <div className="grid min-w-0 gap-3 lg:grid-cols-2">
        <MediaField {...mediaProps} title="Фото-референсы" label="Загрузить фото-референсы" prefix="Фото " kind="image" limit={10} values={recipe.reference_image_urls || []} onChange={urls => patch({ reference_image_urls: urls })} hint="До 10 изображений, до 20 МБ каждое." />
        <MediaField {...mediaProps} disabled={locked || (recipe.scenario === 'edit' && !videos[0])} title={recipe.scenario === 'edit' ? 'Дополнительные видео' : 'Видео-референсы'} label="Загрузить видео-референсы" prefix="Видео " kind="video" limit={recipe.scenario === 'edit' ? 4 : 5} offset={recipe.scenario === 'edit' ? 2 : 1}
          values={recipe.scenario === 'edit' ? videos.slice(1) : videos} onChange={urls => patch({ reference_video_urls: recipe.scenario === 'edit' ? [videos[0] || '', ...urls] : urls })} hint="До 5 видео вместе с исходником. Каждое 1–15 секунд; суммарно до 15 секунд и 100 MB на файл." />
        <MediaField {...mediaProps} title="Аудио-референсы" label="Загрузить аудио-референсы" prefix="Аудио " kind="audio" limit={5} values={recipe.reference_audio_urls || []} onChange={urls => patch({ reference_audio_urls: urls })} hint="WAV/MP3, до 15 MB, 1–15 секунд каждый и до 15 секунд суммарно. Можно использовать только аудио." />
      </div>
      {['reference', 'edit'].includes(recipe.scenario) ? <label className="block space-y-1 text-sm">Дополнительный источник<select aria-label="Дополнительный источник" className={SELECT} disabled={locked} value={extraSource} onChange={event => {
        const kind = event.target.value as 'none' | 'file' | 'link'; setExtraSource(kind)
        patch({ reference_file_urls: kind === 'file' ? recipe.reference_file_urls : [], reference_link_urls: kind === 'link' ? recipe.reference_link_urls : [] })
      }}><option value="none">Без документа и веб-страницы</option><option value="file">Документ</option>{!draftOnly ? <option value="link">Веб-страница</option> : null}</select></label> : null}
      {recipe.scenario === 'file' || extraSource === 'file' ? <MediaField {...mediaProps} title="Документ" label="Загрузить документ" prefix="Файл " kind="file" limit={1} values={recipe.reference_file_urls || []} onChange={urls => patch({ reference_file_urls: urls, reference_link_urls: [] })} hint="PDF, Word, Excel, PowerPoint, Keynote, Pages, Numbers, TXT, MD. До 100 MB и до 50 страниц для страничных форматов." /> : null}
      {recipe.scenario === 'link' || extraSource === 'link' ? <MediaField {...mediaProps} title="Веб-страница" label="Добавить веб-страницу" prefix="Ссылка " kind="link" limit={1} values={recipe.reference_link_urls || []} onChange={urls => patch({ reference_link_urls: urls, reference_file_urls: [] })} hint="Одна публичная страница без входа в аккаунт. Фото, видео и аудио можно добавить выше." /> : null}
    </div> : null}
    <section className={CARD}>
      <label className="block space-y-2 text-sm"><span>{sourceId ? 'Ваши изменения (необязательно)' : recipe.scenario === 'edit' ? 'Что изменить в видео?' : 'Инструкция'}</span>
        <Textarea aria-label="Инструкции Wan" value={recipe.prompt} disabled={locked} onChange={e => patch({ prompt: e.target.value })} rows={5} placeholder={recipe.scenario === 'edit' ? 'Опишите, что изменить в видео и какие детали сохранить.' : 'Опишите, какой результат хотите получить.'} /></label>
      <p className="text-right text-xs text-muted-foreground">{Array.from(recipe.prompt).length.toLocaleString('ru-RU')} / 20 000</p>
      <fieldset disabled={locked} className="grid min-w-0 grid-cols-2 gap-3">
        <label className="space-y-1 text-xs">Качество<select aria-label="Качество Wan" className={SELECT} value={recipe.resolution} onChange={e => patch({ resolution: e.target.value as Wan3PrimeRecipe['resolution'] })}>{['480P', '720P', '1080P'].map(q => <option key={q}>{q}</option>)}</select></label>
        <label className="space-y-1 text-xs">Формат кадра<select aria-label="Формат Wan" className={SELECT} value={recipe.aspect_ratio} onChange={e => patch({ aspect_ratio: e.target.value as Wan3PrimeRecipe['aspect_ratio'] })}>{RATIOS.map(r => <option key={r} value={r}>{r === 'adaptive' ? 'Автоматически' : r}</option>)}</select></label>
        <Wan3DurationSelect value={recipe.duration} max={maxOutputDuration} disabled={locked} onChange={duration => patch({ duration })} />
        <label className="space-y-1 text-xs">Вариант результата, необязательно<Input aria-label="Вариант результата Wan" type="number" min={0} max={2147483647} step={1} placeholder="Случайный" value={recipe.seed ?? ''} onChange={e => patch({ seed: e.target.value === '' ? null : Number(e.target.value) })} /></label>
        <label className="flex items-center gap-2 text-xs"><input type="checkbox" aria-label="Аудио в результате" checked={recipe.audio} onChange={e => patch({ audio: e.target.checked })} />Аудио в результате</label>
        <label className="flex items-center gap-2 text-xs"><input type="checkbox" aria-label="Проверка контента" checked={recipe.nsfw_checker} onChange={e => patch({ nsfw_checker: e.target.checked })} />Проверка контента</label>
      </fieldset>
      <p className="text-xs leading-relaxed text-muted-foreground">{draftOnly ? 'Общая длительность исходных видео и результата — до 30 секунд. Публикация сохраняет настройки без создания видео.' : 'Общая длительность исходных видео и результата — до 30 секунд. Стоимость будет рассчитана до запуска.'}</p>
    </section>
    {draftOnly ? <>{issue ? <p className="text-xs text-muted-foreground">{issue}</p> : null}{error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}</> : <section className={CARD} aria-label="Стоимость Wan">
      {disabledReason || issue ? <p className="text-xs text-muted-foreground">{disabledReason || issue}</p> : null}
      {pending > 0 ? <p role="status" className="text-xs">Загружаю и проверяю материалы…</p> : null}
      {!approved && previewPriceHint && repeatPlan && sourceId &&
        recipe.duration === repeatPlan.recipe.duration &&
        recipe.resolution === repeatPlan.recipe.resolution ?
        <p className="text-sm font-semibold">Цена повтора: {previewPriceHint} <span className="font-normal text-muted-foreground">по настройкам публикации. Точная стоимость — после загрузки и проверки файлов.</span></p> : null}
      <Button type="button" variant="outline" disabled={working || attempted || !!issue || !!disabledReason} onClick={() => { void calculate() }}>{quoting ? 'Рассчитываю…' : 'Рассчитать стоимость'}</Button>
      {approved ? <div className="space-y-1 text-sm" role="status">
        <p className="text-xl font-semibold">{approved.admin_free ? 'Без списания бананов для администратора' : `${approved.auto_duration ? 'Максимальный резерв' : 'Стоимость'}: ${approved.reserve_cost}🍌`}</p>
        <p className="text-xs text-muted-foreground">Вход: {approved.source_video_duration_seconds} с + выход: {approved.billing_duration_seconds - approved.source_video_duration_seconds} с · {approved.auto_duration ? 'максимум' : 'всего'} {approved.billing_duration_seconds} с.</p>
        <p className="text-xs text-muted-foreground">{approved.settlement_notice || (approved.auto_duration ? 'Неиспользованный резерв возвращается после результата.' : 'Показанная стоимость фиксируется при запуске.')}</p>
      </div> : <p className="text-xs text-muted-foreground">Запуск станет доступен после расчёта. Изменение материалов или настроек требует нового расчёта.</p>}
      {error ? <p role="alert" className="break-words text-sm text-destructive">{error}</p> : null}
      {result ? <div role="status" className="space-y-1 rounded-lg border border-border p-3 text-sm"><p>{result.status === 'failed' ? `Генерация не выполнена. Возвращено: ${result.refunded_cost ?? result.reserve_cost}🍌.` : result.status === 'unknown' ? 'Запуск ещё не подтверждён. Проверяем эту же задачу.' : result.status === 'done' ? 'Видео готово.' : 'Видео принято в работу.'}</p><code className="block break-all text-xs">{result.internal_task_id}</code><p className="text-xs text-muted-foreground">Результат появится в истории. Доставка в Telegram зависит от доступности чата.</p></div> : null}
      {approved && !issue && !disabledReason && !attempted ? (
        <GenerationFundingOffer cost={approved.reserve_cost} credits={credits} adminFree={isAdmin || approved.admin_free} />
      ) : null}
      <Button type="button" className="w-full" disabled={working || !!disabledReason || (attempted && !unknown) || (!attempted && (!approved || !!issue || (!isAdmin && !approved.admin_free && credits < approved.reserve_cost)))} onClick={() => { void launch() }}>{sending ? 'Проверяю…' : unknown ? 'Проверить запуск' : 'Запустить Wan'}</Button>
      {result && result.status !== 'unknown' ? <Button type="button" variant="outline" className="w-full" onClick={startNew}>Новая генерация с этими настройками</Button> : null}
    </section>}
  </div>
}
