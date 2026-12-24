'use client'

import { getApiBasePath, getInitData, getStartParamFallback, sendMiniAppClientLog } from './api'
import { MediaUploadError } from './media-upload-error'
import type { UploadedFile, TrendUserField } from './types'

export type Wan3PrimeScenario = 'text' | 'first_frame' | 'first_last' | 'reference' | 'edit' | 'file' | 'link'
export type Wan3PrimeResolution = '480P' | '720P' | '1080P'
export type Wan3PrimeAspectRatio = 'adaptive' | '16:9' | '4:3' | '1:1' | '3:4' | '9:16'

export const WAN3_PRIME_MAX_IMAGE_BYTES = 20 * 1024 * 1024
export const WAN3_PRIME_MAX_VIDEO_BYTES = 100 * 1024 * 1024
export const WAN3_PRIME_MAX_AUDIO_BYTES = 15 * 1024 * 1024
export const WAN3_PRIME_MAX_FILE_BYTES = 100 * 1024 * 1024
const WAN3_PRIME_CHUNK_BYTES = 7 * 1024 * 1024
export const TREND_PREVIEW_MAX_BYTES = 200 * 1024 * 1024
const TREND_PREVIEW_CHUNK_BYTES = 1024 * 1024
const TREND_PREVIEW_REQUEST_TIMEOUT_MS = 30_000

class TrendPreviewRequestTimeout extends Error {}
class Wan3MediaRequestTimeout extends Error {
  constructor() { super('Сервер не ответил за 15 минут. Проверьте сеть и повторите загрузку.') }
}
class Wan3UploadCanResume extends Error {
  constructor() {
    super('Связь прервалась. Нажмите «Повторить загрузку», чтобы продолжить с сохранённого места.')
    this.name = 'Wan3UploadCanResume'
  }
}
class TrendPreviewFinalizationPending extends Error {}

interface TrendPreviewRetryPolicy {
  chunk_retries: number
  retry_delay_ms: number
  finalization_budget_ms: number
}

function validTrendPreviewPolicy(value?: TrendPreviewRetryPolicy): value is TrendPreviewRetryPolicy {
  const within = (n: unknown, min: number, max: number) =>
    typeof n === 'number' && Number.isSafeInteger(n) && n >= min && n <= max
  return Boolean(value && within(value.chunk_retries, 1, 5) && within(value.retry_delay_ms, 250, 5000)
    && within(value.finalization_budget_ms, 120_000, 900_000))
}
// Match the existing Mini App media budget, per request rather than per file.
// A large file may need many chunks; completed chunks must not exhaust its next request.
export const WAN3_PRIME_MEDIA_TIMEOUT_MS = 900_000

async function mediaRequest<T>(request: (signal: AbortSignal) => Promise<T>, signal?: AbortSignal, timeoutMs = WAN3_PRIME_MEDIA_TIMEOUT_MS): Promise<T> {
  const controller = new AbortController()
  const abort = () => controller.abort()
  let timedOut = false
  const timeout = setTimeout(() => { timedOut = true; controller.abort() }, timeoutMs)
  signal?.addEventListener('abort', abort, { once: true })
  if (signal?.aborted) controller.abort()
  let rejectOnAbort: (() => void) | undefined
  try {
    if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError')
    const aborted = new Promise<never>((_, reject) => {
      rejectOnAbort = () => reject(new DOMException('Aborted', 'AbortError'))
      controller.signal.addEventListener('abort', rejectOnAbort, { once: true })
    })
    return await Promise.race([request(controller.signal), aborted])
  } catch (error) {
    if (timedOut && timeoutMs !== WAN3_PRIME_MEDIA_TIMEOUT_MS) throw new TrendPreviewRequestTimeout()
    if (timedOut) throw new Wan3MediaRequestTimeout()
    throw error
  } finally {
    clearTimeout(timeout)
    signal?.removeEventListener('abort', abort)
    if (rejectOnAbort) controller.signal.removeEventListener('abort', rejectOnAbort)
  }
}

export interface Wan3PrimeRecipe {
  model: 'wan_3_prime' | 'wan_3'
  source_feed_gen_id?: number | null
  trend_id?: number | null
  repeat_plan_hash?: string
  repeat_replacements?: Record<string, string>
  repeat_user_values?: Record<string, string>
  scenario: Wan3PrimeScenario
  prompt: string
  resolution: Wan3PrimeResolution
  aspect_ratio: Wan3PrimeAspectRatio
  duration: -1 | number
  audio: boolean
  nsfw_checker: boolean
  seed?: number | null
  first_frame_url?: string | null
  last_frame_url?: string | null
  reference_image_urls?: string[]
  reference_video_urls?: string[]
  reference_audio_urls?: string[]
  reference_file_urls?: string[]
  reference_link_urls?: string[]
}

export interface Wan3PrimeQuoteRequest {
  recipe: Wan3PrimeRecipe
  client_request_id: string
}

export interface Wan3PrimeQuoteResponse {
  ok: true
  quote_hash: string
  reserve_cost: number
  estimated_final_cost?: number | null
  billing_duration_seconds: number
  source_video_duration_seconds: number
  tariff_missing: boolean
  admin_free: boolean
  auto_duration: boolean
  settlement_notice?: string | null
}

export interface Wan3PrimeGenerateRequest extends Wan3PrimeQuoteRequest {
  quote_hash: string
  idempotency_key: string
}

export interface Wan3PrimeGenerateResponse {
  ok: true
  model?: 'wan_3_prime' | 'wan_3' | 'happywan' | 'happywan_prime'
  provider_model?: string
  status: 'queued' | 'accepted' | 'unknown' | 'done' | 'failed'
  charged_cost?: number
  refunded_cost?: number
  internal_task_id: string
  provider_task_id?: string | null
  credits?: number | null
  reserve_cost: number
}

export type Wan3PrimeUploadKind = 'image' | 'video' | 'audio' | 'file'
type ChunkedUploadKind = Wan3PrimeUploadKind | 'trend_video_preview'

export interface Wan3PrimeUploadInitResponse {
  ok: true
  upload_id: string
  chunk_size: number
  expires_at?: string | null
  retry_policy?: TrendPreviewRetryPolicy
}

export interface Wan3PrimeUploadCompleteResponse {
  ok: true
  url: string
  kind: Wan3PrimeUploadKind
  filename: string
  size: number
  reference?: {
    id?: string | number | null
    created_at?: string | null
    source?: string | null
  } | null
}

export interface Wan3PrimeImportResponse {
  ok: true
  url: string
  kind: Wan3PrimeUploadKind | 'link'
  filename?: string | null
  size?: number | null
}

export interface Wan3PrimeOwnerRecipeResponse {
  ok: true
  recipe: Wan3PrimeRecipe
  private_media_redacted?: boolean
}

export class Wan3PrimeApiError extends Error {
  constructor(
    message: string,
    public code: string,
    public status: number,
    public details?: Record<string, unknown>,
  ) {
    super(message)
    this.name = 'Wan3PrimeApiError'
  }
}

// User-facing copy must never expose upstream details, even for known error codes.
export function wan3SafeError(error: unknown, fallback: string): string {
  if (error instanceof Wan3PrimeApiError) {
    if (error.status === 404) return fallback
    const messages: Record<string, string> = {
      wan_publication_invalid: 'Не удалось опубликовать тренд. Проверьте настройки и загруженные файлы, затем повторите.',
      validation_error: 'Проверьте настройки и материалы Wan, затем повторите.',
      duration_total: 'Суммарная длительность исходных видео и результата не должна превышать 30 секунд.',
      stale_quote: 'Стоимость изменилась. Повторите расчёт перед запуском.',
      insufficient_credits: 'Недостаточно бананов для запуска.',
      missing_rate: 'Расчёт стоимости временно недоступен. Попробуйте позже.',
    }
    return messages[error.code] || fallback
  }
  if (error instanceof Error && error.name === 'AbortError') return 'Загрузка отменена. Можно повторить.'
  // Keep actionable local upload validation; arbitrary network messages remain hidden.
  if (error instanceof Error && (/^Wan 3\.0 принимает этот тип файла до \d+ MB\.$/.test(error.message) || [
    'Файл пустой.', 'Откройте Mini App из Telegram и попробуйте снова.',
    'Предыдущая загрузка ещё завершается. Дождитесь подтверждения отмены.',
    'Сервер не ответил за 15 минут. Проверьте сеть и повторите загрузку.',
  ].includes(error.message))) return error.message
  if (error instanceof Wan3PrimeUploadCleanupError || error instanceof Wan3ImageReadError || error instanceof Wan3UploadCanResume) return error.message
  return fallback
}

async function parseWan3Json<T>(response: Response, fallback: string, preserveHttpStatus = false): Promise<T> {
  const text = await response.text()
  let data: any
  try {
    data = JSON.parse(text)
  } catch {
    if (preserveHttpStatus && !response.ok) throw new Wan3PrimeApiError(fallback, '', response.status)
    throw new Error(fallback)
  }
  if (!response.ok || data?.ok === false) {
    throw new Wan3PrimeApiError(
      data?.error || fallback,
      String(data?.code || ''),
      response.status,
      data?.details && typeof data.details === 'object' && !Array.isArray(data.details)
        ? data.details as Record<string, unknown>
        : undefined,
    )
  }
  return data as T
}

async function wan3PostJson<T>(path: string, payload: Record<string, unknown>, signal?: AbortSignal, signedInitData?: string, preserveHttpStatus = false): Promise<T> {
  const initData = signedInitData || getInitData()
  if (!initData) throw new Error('Откройте Mini App из Telegram и попробуйте снова.')
  const response = await fetch(`${getApiBasePath()}/wan3/${path.replace(/^\/+/, '')}`, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      'X-Telegram-Init-Data': initData,
    },
    body: JSON.stringify({
      init_data: initData,
      start_param_fallback: getStartParamFallback(),
      ...payload,
    }),
    cache: 'no-store',
    credentials: 'same-origin',
    signal,
  })
  return parseWan3Json<T>(response, 'Wan 3.0: не удалось выполнить запрос.', preserveHttpStatus)
}

// POST /mini-app/api/wan3/quote
// Body: { init_data, start_param_fallback, client_request_id, recipe }
// Response: Wan3PrimeQuoteResponse. Server is authoritative for owned media,
// source durations, quote_hash, tariff availability, reserve and settlement text.
export function quoteWan3Prime(request: Wan3PrimeQuoteRequest, signal?: AbortSignal) {
  return wan3PostJson<Wan3PrimeQuoteResponse>('quote', request as unknown as Record<string, unknown>, signal)
}

// POST /mini-app/api/wan3/generate
// Body: { init_data, start_param_fallback, client_request_id, idempotency_key, quote_hash, recipe }
// Response: Wan3PrimeGenerateResponse. Duplicate idempotency_key must return the
// existing intent/task and must not create a second provider task.
export function generateWan3Prime(request: Wan3PrimeGenerateRequest, signal?: AbortSignal) {
  return wan3PostJson<Wan3PrimeGenerateResponse>('generate', request as unknown as Record<string, unknown>, signal)
}

// HappyWan is deliberately a separate editor contract. The same durable
// intent endpoints enforce the authenticated administrator role on the server.
export type HappyWanModel = 'happywan' | 'happywan_prime'
export type HappyWanScenario = 'reference' | 'text' | 'frames' | 'edit' | 'extend'
export type HappyWanRatio = Wan3PrimeAspectRatio | '21:9'
export interface HappyWanRecipe {
  model: HappyWanModel
  source_feed_gen_id?: number
  trend_id?: number
  repeat_plan_hash?: string
  repeat_user_values?: Record<string, string>
  repeat_replacements?: Record<string, string>
  scenario: HappyWanScenario
  prompt: string
  duration: number
  resolution: Wan3PrimeResolution
  aspect_ratio: HappyWanRatio
  audio: boolean
  nsfw_checker: true
  output_format: 'mp4'
  return_last_frame: false
  first_frame_url?: string | null
  last_frame_url?: string | null
  reference_image_urls: string[]
  reference_video_urls: string[]
  reference_audio_urls: string[]
}
export type HappyWanDefaults = Partial<Pick<HappyWanRecipe, 'duration' | 'resolution' | 'aspect_ratio' | 'audio'>>
export interface HappyWanQuoteRequest {
  recipe: HappyWanRecipe
  client_request_id: string
}
export interface HappyWanGenerateRequest extends HappyWanQuoteRequest {
  quote_hash: string
  idempotency_key: string
}
export function quoteHappyWan(request: HappyWanQuoteRequest, signal?: AbortSignal) {
  return wan3PostJson<Wan3PrimeQuoteResponse>('quote', request as unknown as Record<string, unknown>, signal)
}
export function generateHappyWan(request: HappyWanGenerateRequest, signal?: AbortSignal) {
  return wan3PostJson<Wan3PrimeGenerateResponse>('generate', request as unknown as Record<string, unknown>, signal)
}

export function fetchHappyWanStatus(taskId: string, signal?: AbortSignal) {
  // Existing authenticated, owner-scoped status route. Unlike the generation
  // route, checking a task cannot reserve a balance or submit to a provider.
  return wan3PostJson<{ ok: true; internal_task_id: string; status: string }>('status', { task_id: taskId }, signal)
}

// POST /mini-app/api/wan3/import
// Body: { init_data, start_param_fallback, kind, url }. Backend performs SSRF-safe,
// bounded import and returns an owned URL for media/file, or validates public link.
export function importWan3PrimeReference(kind: Wan3PrimeUploadKind | 'link', url: string, signal?: AbortSignal) {
  return mediaRequest(activeSignal => wan3PostJson<Wan3PrimeImportResponse>('import', { kind, url }, activeSignal), signal)
}

// POST /mini-app/api/wan3/recipe
// Body: { init_data, start_param_fallback, task_id }. Owner-only; public repeats
// must redact private media and hidden prompts.
export function fetchWan3PrimeOwnerRecipe(taskId: string, signal?: AbortSignal) {
  return wan3PostJson<Wan3PrimeOwnerRecipeResponse>('recipe', { task_id: taskId }, signal)
}

function maxBytesForKind(kind: ChunkedUploadKind): number {
  if (kind === 'trend_video_preview') return TREND_PREVIEW_MAX_BYTES
  if (kind === 'image') return WAN3_PRIME_MAX_IMAGE_BYTES
  if (kind === 'video') return WAN3_PRIME_MAX_VIDEO_BYTES
  if (kind === 'audio') return WAN3_PRIME_MAX_AUDIO_BYTES
  return WAN3_PRIME_MAX_FILE_BYTES
}

function uploadedFileFromWan3(file: File, data: Wan3PrimeUploadCompleteResponse): UploadedFile {
  return {
    id: data.reference?.id ? String(data.reference.id) : `wan3_${Date.now()}_${Math.random().toString(36).slice(2)}`,
    name: data.filename || file.name,
    url: data.url,
    type: data.kind === 'file' ? 'image' : data.kind,
    size: data.size || file.size,
    saved_reference_id: data.reference?.id ? String(data.reference.id) : null,
    created_at: data.reference?.created_at || null,
    source: data.reference?.source || 'miniapp_wan3_prime',
  }
}

interface PendingWanUpload {
  upload_id: string
  kind: ChunkedUploadKind
  filename: string
  size: number
  content_type: string
  phase: 'initializing' | 'known' | 'finalizing'
  retry_policy?: TrendPreviewRetryPolicy
}
interface UploadScope { key: string; storageKey?: string }
const pendingUploads = new Map<string, PendingWanUpload>()
const activeUploads = new Set<string>()
const finalizingTrendFiles = new WeakMap<File, string>()

interface ReferenceUploadProgress {
  uploadId: string
  chunkSize: number
  nextIndex: number
  jsonChunks: boolean
}
const resumableReferences = new WeakMap<File, Map<string, ReferenceUploadProgress>>()

function rememberReferenceProgress(file: File, scope: UploadScope, progress: ReferenceUploadProgress | null) {
  const saved = resumableReferences.get(file)
  if (progress === null) {
    saved?.delete(scope.key)
    if (!saved?.size) resumableReferences.delete(file)
  } else {
    const scoped = saved ?? new Map<string, ReferenceUploadProgress>()
    scoped.set(scope.key, progress)
    resumableReferences.set(file, scoped)
  }
}

export class Wan3PrimeUploadCleanupError extends Error {
  constructor() {
    super('Не удалось подтвердить отмену предыдущей загрузки. Повтор сначала проверит и освободит её; новая загрузка пока не создаётся.')
    this.name = 'Wan3PrimeUploadCleanupError'
  }
}

function uploadScope(initData: string, trend: boolean): UploadScope {
  const namespace = trend ? 'trend-preview' : ''
  try {
    const user = JSON.parse(new URLSearchParams(initData).get('user') || 'null')
    if (Number.isSafeInteger(user?.id) && user.id > 0) {
      return trend
        ? { key: `${namespace}:${user.id}`, storageKey: `__trend_preview_pending_upload_${user.id}` }
        : { key: `owner:${user.id}`, storageKey: `__wan3_pending_upload_${user.id}` }
    }
  } catch { /* Non-Telegram test/auth payloads stay memory-only. */ }
  return { key: trend ? `${namespace}:${initData}` : initData }
}

function rememberUpload(scope: UploadScope, pending: PendingWanUpload | null) {
  if (pending) pendingUploads.set(scope.key, pending)
  else pendingUploads.delete(scope.key)
  if (!scope.storageKey) return
  try {
    if (pending) sessionStorage.setItem(scope.storageKey, JSON.stringify(pending))
    else sessionStorage.removeItem(scope.storageKey)
  } catch { /* Storage can be unavailable; the in-memory fence remains active. */ }
}

function previousUpload(scope: UploadScope): PendingWanUpload | undefined {
  const existing = pendingUploads.get(scope.key)
  if (existing || !scope.storageKey) return existing
  try {
    const saved = JSON.parse(sessionStorage.getItem(scope.storageKey) || 'null')
    if (saved && /^[a-f0-9]{32}$/.test(saved.upload_id) && ['image', 'video', 'audio', 'file', 'trend_video_preview'].includes(saved.kind)
      && typeof saved.filename === 'string' && typeof saved.content_type === 'string'
      && Number.isSafeInteger(saved.size) && saved.size > 0 && ['initializing', 'known', 'finalizing'].includes(saved.phase)) {
      pendingUploads.set(scope.key, saved)
      return saved
    }
  } catch { /* No usable persisted reservation. */ }
}

function initializeUpload(pending: PendingWanUpload, initData: string) {
  const { upload_id, kind, filename, size, content_type } = pending
  const payload = { upload_id, kind, filename, size, content_type }
  // Do not bind init to the UI abort signal: capture its reservation before cancelling.
  // The per-request deadline still bounds a lost response. The chosen ID is durable.
  const trend = kind === 'trend_video_preview'
  return mediaRequest(
    signal => wan3PostJson<Wan3PrimeUploadInitResponse>('upload/init', payload, signal, initData, trend),
    undefined, trend ? TREND_PREVIEW_REQUEST_TIMEOUT_MS : undefined,
  )
}

function uploadConflict(error: unknown): boolean {
  return error instanceof Wan3PrimeApiError && error.status === 409 && error.code === 'upload_session_conflict'
}

function rejectedBeforeReservation(error: unknown): boolean {
  // These exact backend validations run before reservation creation. Only a fresh
  // first attempt may be cleared here; never clear a previously uncertain init.
  return error instanceof Wan3PrimeApiError && error.status === 400 && error.code === 'validation_error'
    && ['Unsupported upload kind', 'Upload size is not allowed', 'Upload extension is not allowed', 'Invalid upload ID'].includes(error.message)
}

async function releaseUpload(scope: UploadScope, pending: PendingWanUpload, initData: string) {
  try {
    if (pending.phase === 'initializing') {
      try {
        const initialized = await initializeUpload(pending, initData)
        if (initialized.upload_id !== pending.upload_id) throw new Error('Unexpected upload session')
      } catch (error) {
        // Existing-key conflicts are a durable fence against delayed init creation.
        if (!uploadConflict(error)) throw error
      }
      pending.phase = 'known'; rememberUpload(scope, pending)
    }
    const cancelled = await mediaRequest(signal => wan3PostJson<{ ok: true; status: 'cancelled' | 'completed' | 'not_found' }>(
      'upload/cancel', { upload_id: pending.upload_id }, signal, initData,
    ), undefined, pending.kind === 'trend_video_preview' ? TREND_PREVIEW_REQUEST_TIMEOUT_MS : undefined)
    if (!['cancelled', 'completed', 'not_found'].includes(cancelled.status)) throw new Error('Unconfirmed upload cancellation')
    rememberUpload(scope, null)
  } catch { throw new Wan3PrimeUploadCleanupError() }
}


// A selected file is resumable only within this page, not by filename or size.
export async function discardResumableWanReference(file: File): Promise<void> {
  if (!resumableReferences.has(file)) return
  const initData = getInitData()
  if (!initData) throw new Wan3PrimeUploadCleanupError()
  const scope = uploadScope(initData, false)
  const saved = resumableReferences.get(file)?.get(scope.key)
  if (!saved) return
  const pending = previousUpload(scope)
  if (pending?.upload_id !== saved.uploadId) {
    rememberReferenceProgress(file, scope, null)
    return
  }
  if (activeUploads.has(scope.key)) throw new Wan3PrimeUploadCleanupError()
  activeUploads.add(scope.key)
  try {
    await releaseUpload(scope, pending, initData)
    rememberReferenceProgress(file, scope, null)
  } finally { activeUploads.delete(scope.key) }
}

function preferJsonChunks(): boolean {
  if (typeof navigator === 'undefined') return false
  return /iPhone|iPad|iPod|Android/i.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
}

export class Wan3ImageReadError extends Error {
  constructor() {
    super('Не удалось прочитать выбранное фото. Выберите его заново из памяти телефона.')
    this.name = 'Wan3ImageReadError'
  }
}

const preparedImages = new WeakSet<File>()

function snapshotPickedImage(file: File, signal: AbortSignal): Promise<File> {
  return new Promise((resolve, reject) => {
    let reader: FileReader | null = null
    let settled = false
    let fallbackStarted = false
    const cleanup = () => {
      signal.removeEventListener('abort', abort)
      if (reader) reader.onload = reader.onerror = reader.onabort = null
    }
    const fail = () => {
      if (settled) return
      settled = true; cleanup(); reject(new Wan3ImageReadError())
    }
    const accept = (bytes: unknown, fromReader: boolean) => {
      if (settled) return
      if (!(bytes instanceof ArrayBuffer) || bytes.byteLength !== file.size) {
        // Some Telegram WebViews report a successful FileReader load but return
        // incomplete bytes. Try the independent Blob API before discarding the
        // user's selected photo; never upload a truncated snapshot.
        if (fromReader) tryBlobFallback()
        else fail()
        return
      }
      try {
        const prepared = new File([bytes], file.name, { type: file.type, lastModified: file.lastModified })
        preparedImages.add(prepared)
        settled = true; cleanup(); resolve(prepared)
      } catch { fail() }
    }
    const abort = () => {
      if (settled) return
      settled = true; cleanup()
      try { reader?.abort() } catch { /* Reader may already have failed. */ }
      reject(new DOMException('Aborted', 'AbortError'))
    }
    const tryBlobFallback = () => {
      if (settled || fallbackStarted) return
      if (signal.aborted) { abort(); return }
      fallbackStarted = true
      // Native picker-backed FileReader may throw at construction, fail while
      // reading, or return a truncated result. Blob.arrayBuffer is independent.
      if (reader) reader.onload = reader.onerror = reader.onabort = null
      if (typeof file.arrayBuffer !== 'function') { fail(); return }
      try {
        void file.arrayBuffer().then(
          bytes => { if (signal.aborted) abort(); else accept(bytes, false) },
          () => fail(),
        )
      } catch { fail() }
    }
    signal.addEventListener('abort', abort, { once: true })
    if (signal.aborted) { abort(); return }
    try {
      reader = new FileReader()
      reader.onerror = tryBlobFallback
      reader.onabort = () => { if (signal.aborted) abort(); else tryBlobFallback() }
      reader.onload = () => accept(reader?.result, true)
      // Snapshot synchronously after the picker event, before the first await.
      reader.readAsArrayBuffer(file)
    } catch { tryBlobFallback() }
  })
}

export function prepareWan3Image(file: File, signal?: AbortSignal): Promise<File> {
  if (file.size <= 0) return Promise.reject(new Error('Файл пустой.'))
  if (file.size > WAN3_PRIME_MAX_IMAGE_BYTES) return Promise.reject(new Error(`Wan 3.0 принимает этот тип файла до ${Math.round(WAN3_PRIME_MAX_IMAGE_BYTES / 1024 / 1024)} MB.`))
  if (signal?.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'))
  if (preparedImages.has(file)) return Promise.resolve(file)
  const startedAt = Date.now()
  return mediaRequest(activeSignal => snapshotPickedImage(file, activeSignal), signal).catch(error => {
    if (!(error instanceof Error && error.name === 'AbortError')) sendMiniAppClientLog?.('wan3-upload-error', {
      upload_stage: 'read', error_code: 'image_read_failed', file_kind: 'image',
      file_size: file.size, duration_ms: Date.now() - startedAt, status: 0,
    })
    throw error
  })
}

function chunkToBase64(chunk: Blob, signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    const cleanup = () => { signal.removeEventListener('abort', abort); reader.onload = reader.onerror = reader.onabort = null }
    const abort = () => { cleanup(); reader.abort(); reject(new DOMException('Aborted', 'AbortError')) }
    reader.onerror = () => { cleanup(); reject(new Error('Не удалось прочитать часть файла. Повторите загрузку.')) }
    reader.onabort = () => { cleanup(); reject(new DOMException('Aborted', 'AbortError')) }
    reader.onload = () => {
      const encoded = String(reader.result || '').split(',', 2)[1]
      cleanup()
      if (encoded) resolve(encoded)
      else reject(new Error('Не удалось подготовить часть файла. Повторите загрузку.'))
    }
    signal.addEventListener('abort', abort, { once: true })
    if (signal.aborted) { abort(); return }
    try { reader.readAsDataURL(chunk) } catch (error) { cleanup(); reject(error) }
  })
}

// Chunked upload contract:
// 1. POST /wan3/upload/init { upload_id, kind, filename, size, content_type }
// 2. POST /wan3/upload/chunk multipart { upload_id, index, total, chunk }
//    or bounded JSON { upload_id, index, total, chunk_base64 } for mobile WebViews.
// 3. POST /wan3/upload/complete { upload_id }
// 4. On interrupted work: reconcile uncertain init with the same ID, then
//    POST /wan3/upload/cancel { upload_id }. Never remove completed media.
// Parent lifecycle wires these routes to owned media validation/storage.
type UploadProgress = (uploadedBytes: number, totalBytes: number) => void

function transientTrendPreviewError(error: unknown): boolean {
  return error instanceof TypeError || error instanceof TrendPreviewRequestTimeout
    || (error instanceof Wan3PrimeApiError && (error.status === 408 || error.status === 499 || error.status >= 500))
}

async function retryTrendPreviewChunk<T>(send: () => Promise<T>, policy: TrendPreviewRetryPolicy, signal?: AbortSignal): Promise<T> {
  for (let attempt = 0; ; attempt += 1) {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    try {
      return await send()
    } catch (error) {
      if (!transientTrendPreviewError(error) || attempt >= policy.chunk_retries || signal?.aborted) throw error
      await new Promise(resolve => setTimeout(resolve, (attempt + 1) * policy.retry_delay_ms))
    }
  }
}

async function finishTrendPreview(pending: PendingWanUpload, file: File, initData: string, signal?: AbortSignal): Promise<UploadedFile> {
  const policy = pending.retry_policy
  if (!validTrendPreviewPolicy(policy)) throw new Error('Invalid trend preview retry policy')
  const deadline = Date.now() + policy.finalization_budget_ms
  while (Date.now() < deadline) {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    try {
      // The same completed session is safe to query again if its response was lost.
      const completed = await mediaRequest(activeSignal => wan3PostJson<Wan3PrimeUploadCompleteResponse>(
        'upload/complete', { upload_id: pending.upload_id }, activeSignal, initData, true,
      ), signal, Math.min(100_000, Math.max(1, deadline - Date.now())))
      if (!completed.url || completed.kind !== 'video') throw new Error('Invalid trend preview response')
      return { ...uploadedFileFromWan3(file, completed), source: 'miniapp_trend' }
    } catch (error) {
      const assembling = error instanceof Wan3PrimeApiError && error.status === 409 && error.code === 'upload_finalizing'
      if ((!assembling && !transientTrendPreviewError(error)) || signal?.aborted) throw error
      const delay = Math.min(policy.retry_delay_ms * 4, deadline - Date.now())
      if (delay > 0) await new Promise(resolve => setTimeout(resolve, delay))
    }
  }
  throw new TrendPreviewFinalizationPending()
}

export function uploadWan3PrimeReference(
  kind: Wan3PrimeUploadKind, file: File, signal?: AbortSignal, onProgress?: UploadProgress,
  options?: { resumeOnTimeout?: boolean },
): Promise<UploadedFile> {
  return uploadChunkedMedia(kind, file, signal, onProgress, options?.resumeOnTimeout)
}

export async function uploadTrendPreviewVideo(file: File, signal?: AbortSignal, onProgress?: UploadProgress): Promise<UploadedFile> {
  try {
    return await uploadChunkedMedia('trend_video_preview', file, signal, onProgress)
  } catch (error) {
    if (signal?.aborted) throw error
    if (error instanceof Wan3PrimeApiError && error.status === 403) {
      throw new MediaUploadError('Для загрузки промо-видео нужен доступ администратора.')
    }
    if (error instanceof Wan3PrimeApiError && error.status === 401) {
      throw new MediaUploadError('Откройте Mini App заново из Telegram.')
    }
    if (error instanceof TrendPreviewFinalizationPending) {
      throw new MediaUploadError('Сервер ещё сохраняет промо-видео. Кнопка повтора проверит эту загрузку без отправки файла заново.')
    }
    throw new MediaUploadError('Не удалось сохранить промо-видео. Можно повторить загрузку без повторного выбора файла.')
  }
}

// Keep the existing retry available while the WebView explicitly reports offline.
function waitForReferenceConnection(signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'))
  if (typeof window === 'undefined' || navigator.onLine !== false) return Promise.resolve()
  return new Promise((resolve, reject) => {
    function cleanup() {
      window.clearTimeout(timer)
      window.removeEventListener('online', reconnect)
      signal?.removeEventListener('abort', abort)
    }
    function reconnect() {
      cleanup()
      resolve()
    }
    function abort() {
      cleanup()
      reject(new DOMException('Aborted', 'AbortError'))
    }
    const timer = window.setTimeout(() => {
      cleanup()
      reject(new Wan3MediaRequestTimeout())
    }, WAN3_PRIME_MEDIA_TIMEOUT_MS)
    window.addEventListener('online', reconnect)
    signal?.addEventListener('abort', abort, { once: true })
  })
}

function transientReferenceUploadError(error: unknown): boolean {
  return error instanceof Wan3MediaRequestTimeout || error instanceof TypeError ||
    (error instanceof Wan3PrimeApiError && ([408, 504, 524].includes(error.status)
      || (error.status === 499 && error.code === 'upload_interrupted')))
}

async function uploadChunkedMedia(
  kind: ChunkedUploadKind, file: File, signal?: AbortSignal, onProgress?: UploadProgress, resumeOnTimeout = false,
): Promise<UploadedFile> {
  const selectedFile = file
  const trend = kind === 'trend_video_preview'
  if (file.size <= 0) throw new Error('Файл пустой.')
  const maxBytes = maxBytesForKind(kind)
  if (file.size > maxBytes) throw new Error(trend ? 'Промо-видео слишком большое, максимум 200 МБ.' : `Wan 3.0 принимает этот тип файла до ${Math.round(maxBytes / 1024 / 1024)} MB.`)
  const initData = getInitData()
  if (!initData) throw new Error('Откройте Mini App из Telegram и попробуйте снова.')
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
  const scope = uploadScope(initData, trend)
  if (activeUploads.has(scope.key)) throw new Error('Предыдущая загрузка ещё завершается. Дождитесь подтверждения отмены.')
  activeUploads.add(scope.key)
  let pending: PendingWanUpload | undefined
  let checkpoint: ReferenceUploadProgress | undefined
  let stage = kind === 'image' ? 'read' : 'init'
  const startedAt = Date.now()
  try {
    // Provider image limits bound this copy to 20 MiB. Keep video/audio/file
    // uploads streamed through their existing chunk transport.
    if (kind === 'image') file = await prepareWan3Image(file, signal)
    stage = 'cleanup'
    const previous = previousUpload(scope)
    if (trend && previous?.phase === 'finalizing') {
      if (finalizingTrendFiles.get(file) === previous.upload_id && validTrendPreviewPolicy(previous.retry_policy)) {
        pending = previous
        stage = 'complete'
        onProgress?.(file.size, file.size)
        const uploaded = await finishTrendPreview(previous, file, initData, signal)
        rememberUpload(scope, null)
        finalizingTrendFiles.delete(file)
        return uploaded
      }
      // A replacement may be chosen while the old file is still finishing.
      // Let the server reconcile or expire the old upload; don't cancel it.
    }
    const resume = resumeOnTimeout ? resumableReferences.get(selectedFile)?.get(scope.key) : undefined
    if (previous?.phase === 'known' && previous.kind === kind && resume?.uploadId === previous.upload_id) {
      pending = previous
      checkpoint = resume
    } else if (previous && !(trend && previous.phase === 'finalizing')) {
      await releaseUpload(scope, previous, initData)
    }
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    const contentType = file.type || 'application/octet-stream'
    let chunkSize: number
    let trendPolicy: TrendPreviewRetryPolicy | undefined
    if (pending && checkpoint) {
      chunkSize = checkpoint.chunkSize
    } else {
      stage = 'init'
      pending = { upload_id: crypto.randomUUID().replace(/-/g, ''), kind, filename: file.name,
        size: file.size, content_type: contentType, phase: 'initializing' }
      rememberUpload(scope, pending)
      onProgress?.(0, file.size)
      const init = await initializeUpload(pending, initData)
      if (init.upload_id !== pending.upload_id) throw new Error('Сервер вернул другую сессию загрузки.')
      pending.phase = 'known'; rememberUpload(scope, pending)
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
      trendPolicy = trend && validTrendPreviewPolicy(init.retry_policy) ? init.retry_policy : undefined
      if (trend && (init.chunk_size !== TREND_PREVIEW_CHUNK_BYTES || !trendPolicy)) {
        throw new Error('Сервер не поддерживает загрузку промо-видео по частям.')
      }
      chunkSize = Number.isFinite(init.chunk_size) && init.chunk_size > 0 ? init.chunk_size : WAN3_PRIME_CHUNK_BYTES
    }
    const uploadId = pending.upload_id
    const total = Math.ceil(file.size / chunkSize)
    let jsonChunks = checkpoint?.jsonChunks ?? preferJsonChunks()
    if (checkpoint) onProgress?.(Math.min(file.size, checkpoint.nextIndex * chunkSize), file.size)
    if (resumeOnTimeout && !checkpoint) {
      checkpoint = { uploadId, chunkSize, nextIndex: 0, jsonChunks }
    }
    stage = 'chunk'
    for (let index = checkpoint?.nextIndex || 0; index < total; index += 1) {
      const chunk = file.slice(index * chunkSize, Math.min(file.size, (index + 1) * chunkSize), contentType)
      const sendJsonChunk = () => mediaRequest(async activeSignal => {
        const chunk_base64 = await chunkToBase64(chunk, activeSignal)
        return wan3PostJson<{ ok: true }>('upload/chunk', { upload_id: uploadId, index, total, chunk_base64 }, activeSignal, initData, true)
      }, signal, trend ? TREND_PREVIEW_REQUEST_TIMEOUT_MS : undefined)
      if (trendPolicy) {
        await retryTrendPreviewChunk(sendJsonChunk, trendPolicy, signal)
        if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
        onProgress?.(Math.min(file.size, (index + 1) * chunkSize), file.size)
        continue
      }
      try {
        if (jsonChunks) await sendJsonChunk()
        else {
          const form = new FormData()
          form.append('init_data', initData)
          form.append('start_param_fallback', getStartParamFallback())
          form.append('upload_id', uploadId)
          form.append('index', String(index))
          form.append('total', String(total))
          form.append('chunk', chunk, file.name)
          await mediaRequest(async activeSignal => {
            const response = await fetch(`${getApiBasePath()}/wan3/upload/chunk`, {
              method: 'POST',
              headers: { Accept: 'application/json', 'X-Telegram-Init-Data': initData },
              body: form,
              cache: 'no-store',
              credentials: 'same-origin',
              signal: activeSignal,
            })
            return parseWan3Json<{ ok: true }>(response, 'Wan 3.0: не удалось загрузить часть файла.', true)
          }, signal)
        }
      } catch (error) {
        if (signal?.aborted) throw error
        const interrupted = error instanceof TypeError || (error instanceof Wan3PrimeApiError && error.status === 499 && error.code === 'upload_interrupted')
        const malformedMultipart = error instanceof Wan3PrimeApiError && error.status === 400 && error.code === 'invalid_upload_multipart'
        const timedOut = error instanceof Wan3PrimeApiError && [408, 504, 524].includes(error.status)
        if (!interrupted && !malformedMultipart && !timedOut) throw error
        // One retry of the same idempotent chunk; never recreate a reservation,
        // retry authorization/validation failures, or restart an aborted upload.
        jsonChunks = true
        if (checkpoint) {
          checkpoint.jsonChunks = true
          await waitForReferenceConnection(signal)
        }
        await sendJsonChunk()
      }
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
      if (checkpoint) checkpoint.nextIndex = index + 1
      onProgress?.(Math.min(file.size, (index + 1) * chunkSize), file.size)
    }

    stage = 'complete'
    if (trendPolicy) {
      pending.phase = 'finalizing'
      pending.retry_policy = trendPolicy
      rememberUpload(scope, pending)
      finalizingTrendFiles.set(file, pending.upload_id)
      const uploaded = await finishTrendPreview(pending, file, initData, signal)
      rememberUpload(scope, null)
      finalizingTrendFiles.delete(file)
      return uploaded
    }
    const completed = await mediaRequest(activeSignal => wan3PostJson<Wan3PrimeUploadCompleteResponse>('upload/complete', {
      upload_id: uploadId,
    }, activeSignal, initData, resumeOnTimeout), signal)
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    rememberUpload(scope, null)
    rememberReferenceProgress(selectedFile, scope, null)
    return uploadedFileFromWan3(file, completed)
  } catch (error) {
    if (stage !== 'read' && !(error instanceof Error && error.name === 'AbortError')) {
      sendMiniAppClientLog?.('wan3-upload-error', {
        upload_id: pending?.upload_id || previousUpload(scope)?.upload_id || '', upload_stage: stage,
        error_code: error instanceof Wan3PrimeApiError ? error.code : error instanceof Wan3ImageReadError ? 'image_read_failed' : 'upload_failed',
        file_kind: kind, file_size: file.size, duration_ms: Date.now() - startedAt,
        status: error instanceof Wan3PrimeApiError ? error.status : 0,
      })
    }
    const completing = stage === 'complete' && error instanceof Wan3PrimeApiError
      && error.status === 409 && error.code === 'upload_finalizing'
    if (pending && checkpoint && !signal?.aborted && (stage === 'chunk' || stage === 'complete')
        && (transientReferenceUploadError(error) || completing)) {
      rememberReferenceProgress(selectedFile, scope, checkpoint)
      throw new Wan3UploadCanResume()
    }
    if (pending) {
      rememberReferenceProgress(selectedFile, scope, null)
      if (pending.phase === 'finalizing') {
        if (error instanceof TrendPreviewFinalizationPending || signal?.aborted) throw error
        finalizingTrendFiles.delete(file)
      }
      if (pending.phase === 'initializing' && (rejectedBeforeReservation(error)
        || (trend && error instanceof Wan3PrimeApiError && [401, 403].includes(error.status)))) {
        rememberUpload(scope, null)
        throw error
      }
      if (pending.phase === 'initializing') throw new Wan3PrimeUploadCleanupError()
      await releaseUpload(scope, pending, initData)
    }
    throw error
  } finally { activeUploads.delete(scope.key) }
}

export interface Wan3PrimeRepeatSlot {
  key: string
  kind: Wan3PrimeUploadKind | 'link'
  role: 'first_frame' | 'last_frame' | 'source_video' | 'reference'
  index: number
  binding: 'fixed' | 'upload' | 'choice'
  label?: string
}
export type WanTrendRecipe = Wan3PrimeRecipe | HappyWanRecipe
export interface Wan3PrimeRepeatPlan<T extends WanTrendRecipe = Wan3PrimeRecipe> {
  ok: true
  source_feed_gen_id?: number
  trend_id?: number
  repeat_plan_hash: string
  recipe: T
  slots: Wan3PrimeRepeatSlot[]
  repeat_user_fields?: TrendUserField[]
}
export async function fetchWan3PrimeRepeatPlan<T extends WanTrendRecipe = Wan3PrimeRecipe>(sourceId: number, signal?: AbortSignal): Promise<Wan3PrimeRepeatPlan<T>> {
  return wan3PostJson('repeat-plan', { source_feed_gen_id: sourceId }, signal)
}

export async function fetchWan3PrimeTrendPlan<T extends WanTrendRecipe = Wan3PrimeRecipe>(trendId: number, signal?: AbortSignal): Promise<Wan3PrimeRepeatPlan<T>> {
  return wan3PostJson('repeat-plan', { trend_id: trendId }, signal)
}
export async function fetchWan3PrimeTrendRecipe(taskId: string): Promise<{ ok: true; recipe: Wan3PrimeRecipe | HappyWanRecipe; slots: Array<Wan3PrimeRepeatSlot & { url: string }> }> {
  return wan3PostJson('trends/recipe', { task_id: taskId })
}
export async function publishWan3PrimeTrend(payload: { task_id: string; title: string; description: string; replacement_keys: string[]; reference_labels?: Record<string, string> }): Promise<{ ok: true; trend_id: number; replayed: boolean }> {
  return wan3PostJson('trends/publish', payload)
}
