'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Film,
  ImagePlus,
  Loader2,
  Plus,
  RefreshCcw,
  Ruler,
  Sparkles,
  Weight,
  X,
} from 'lucide-react'
import { useApp } from '@/lib/app-context'
import { uploadFile } from '@/lib/api'
import {
  createTrendRunRequestId,
  quoteTrendVideo,
  type TrendVideoQuote,
  runPinterestRepeatTrend,
  runTrend as runTrendApi,
  type TrendReferenceInput,
  TrendRunRequestError,
} from '@/lib/trend-api'
import { mediaAspectRatio, normalizeMiniAppMediaUrl, videoPreviewFrameUrl } from '@/lib/media-url'
import { formatTrendRepeatCost, formatTrendRepeatPrice } from '@/lib/trend-price'
import { isHappyWanTrendItem, isWanTrendItem } from '@/lib/trend-settings'
import { HappyWanForm, isHappyWanModel } from '@/components/forms/happywan-form'
import type { PromptItem, TrendReferenceSlot, TrendUserField, UploadedFile } from '@/lib/types'
import { Button } from '@/components/ui/button'
import { Wan3PrimeForm } from '@/components/forms/wan3-prime-form'
import { GenerationFundingOffer } from '@/components/generation-funding-offer'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'

type RunnerPhase = 'idle' | 'uploading' | 'generating' | 'error'
type PinterestModel = 'banana_pro' | 'seedream_5_pro'

interface TrendRunnerDialogProps {
  trend: PromptItem | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

const IMAGE_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'webp', 'heic', 'heif', 'avif'])
const VIDEO_EXTENSIONS = new Set(['mp4', 'mov'])
const AUDIO_EXTENSIONS = new Set(['mp3', 'wav'])
const MAX_REFERENCES = 12
const MAX_PINTEREST_ANGLES = 5
const DEFAULT_TWO_PHOTO_LABELS = ['РЕФЕРЕНС', 'ТЫ']

function isPinterestRepeatItem(trend: PromptItem | null): boolean {
  if (!trend) return false
  const tags = new Set((trend.tags || []).map((tag) => String(tag || '').trim().toLowerCase()))
  const title = String(trend.title || '').toLowerCase()
  return (
    tags.has('pinterest') ||
    tags.has('pinterest-repeat') ||
    tags.has('repeat-pinterest') ||
    title.includes('pinterest')
  )
}

function parseOptionalNumber(value: string): number | null {
  const normalized = value.trim()
  if (!normalized) return null
  const parsed = Number(normalized)
  return Number.isFinite(parsed) ? Math.trunc(parsed) : null
}

function isTrendUserFieldValueValid(field: TrendUserField, value: string): boolean {
  const normalized = value.trim()
  if (!normalized) return field.required === false
  if (field.type === 'number') {
    const parsed = Number(normalized.replace(',', '.'))
    return Number.isFinite(parsed)
  }
  const maxLength = Math.max(1, Math.min(160, field.max_length || 80))
  return normalized.length <= maxLength
}

function trendRunFingerprint(
  trendId: number,
  referenceUrls: string[],
  userValues: Record<string, string>,
  modelEditVersion?: number,
): string {
  return JSON.stringify({
    trendId, modelEditVersion,
    referenceUrls,
    userValues: Object.fromEntries(
      Object.entries(userValues).sort(([left], [right]) => left.localeCompare(right)),
    ),
  })
}

export function TrendRunnerDialog({
  trend,
  open,
  onOpenChange,
}: TrendRunnerDialogProps) {
  const {
    state,
    isBalanceOpen,
    addTask,
    setCredits,
    setTaskDetail,
    selectTask,
    addSavedReference,
  } = useApp()
  const inputRefs = useRef<Array<HTMLInputElement | null>>([])
  const previewRefs = useRef<string[]>([])
  const trendRunRequestRef = useRef<{ fingerprint: string; id: string } | null>(null)
  const [phase, setPhase] = useState<RunnerPhase>('idle')
  const [error, setError] = useState<string | null>(null)
  const [previewUrls, setPreviewUrls] = useState<Array<string | null>>([])
  const [uploadedReferences, setUploadedReferences] = useState<Array<UploadedFile | null>>([])
  const [identityAngles, setIdentityAngles] = useState<UploadedFile[]>([])
  const [identityAnglePreviews, setIdentityAnglePreviews] = useState<string[]>([])
  const [heightCm, setHeightCm] = useState('')
  const [weightKg, setWeightKg] = useState('')
  const [pinterestModel, setPinterestModel] = useState<PinterestModel>('banana_pro')
  const [userValues, setUserValues] = useState<Record<string, string>>({})
  const [trendPreviewFailed, setTrendPreviewFailed] = useState(false)
  const [retryingTrendFingerprint, setRetryingTrendFingerprint] = useState<string | null>(null)
  const [approvedTrendQuote, setApprovedTrendQuote] = useState<{ fingerprint: string; quote: TrendVideoQuote } | null>(null)

  const pinterestRepeat = isPinterestRepeatItem(trend)
  const repeatCost = formatTrendRepeatCost(trend?.repeat_cost)
  const busy = phase === 'uploading' || phase === 'generating'
  const maxPinterestAngles = pinterestModel === 'seedream_5_pro' ? 3 : MAX_PINTEREST_ANGLES
  const isVideoTrend = trend?.generation_settings?.kind === 'video'
  const modelEditVersion = trend?.generation_settings?.model_edit_version
  const userFields = useMemo(
    () => (trend?.generation_settings?.user_fields || []).slice(0, 6),
    [trend?.generation_settings?.user_fields],
  )
  const userFieldsReady = userFields.every((field) =>
    isTrendUserFieldValueValid(field, userValues[field.key] || ''),
  )
  const configuredReferenceCount = Number(trend?.generation_settings?.reference_count || 0)
  const referenceSlots = useMemo<TrendReferenceSlot[]>(() => {
    const slots = trend?.generation_settings?.reference_slots
    if (!Array.isArray(slots) || !slots.length) return []
    return slots.slice(0, MAX_REFERENCES)
  }, [trend?.generation_settings?.reference_slots])
  const typedSlots = referenceSlots.length > 0
  const exactReferenceCount = pinterestRepeat
    ? 2
    : typedSlots
      ? referenceSlots.length
      : Number.isFinite(configuredReferenceCount) && configuredReferenceCount > 0
        ? Math.min(MAX_REFERENCES, Math.trunc(configuredReferenceCount))
        : 0
  const exactSlots = exactReferenceCount > 0
  const referenceLabels = exactSlots
    ? Array.from({ length: exactReferenceCount }, (_, index) =>
        pinterestRepeat
          ? DEFAULT_TWO_PHOTO_LABELS[index] || `ФОТО ${index + 1}`
          : referenceSlots[index]?.label?.trim() ||
            trend?.generation_settings?.reference_labels?.[index]?.trim() ||
            `Референс ${index + 1}`,
      )
    : []
  const completedReferences = uploadedReferences.filter(
    (reference): reference is UploadedFile => Boolean(reference),
  )
  const currentTrendQuoteFingerprint = trend
    ? trendRunFingerprint(trend.id, completedReferences.map((reference) => reference.url), userValues, modelEditVersion)
    : ''
  const confirmedTrendQuote = approvedTrendQuote?.fingerprint === currentTrendQuoteFingerprint
    ? approvedTrendQuote.quote
    : null
  const insufficientTrendCredits = Boolean(
    confirmedTrendQuote && !confirmedTrendQuote.admin_free && !state.user.isAdmin &&
    state.user.credits < confirmedTrendQuote.cost && retryingTrendFingerprint !== currentTrendQuoteFingerprint,
  )
  const parsedHeight = parseOptionalNumber(heightCm)
  const parsedWeight = parseOptionalNumber(weightKg)
  const validHeight = parsedHeight !== null && parsedHeight >= 120 && parsedHeight <= 230
  const validWeight = parsedWeight !== null && parsedWeight >= 30 && parsedWeight <= 250
  const pinterestPrimaryReady = Boolean(uploadedReferences[0] && uploadedReferences[1])
  const referencesReady = exactSlots
    ? completedReferences.length === exactReferenceCount
    : completedReferences.length > 0
  const readyToGenerate = pinterestRepeat
    ? pinterestPrimaryReady && validHeight && validWeight
    : referencesReady && userFieldsReady

  const clearPreviews = useCallback(() => {
    for (const previewUrl of previewRefs.current) {
      if (previewUrl.startsWith('blob:')) URL.revokeObjectURL(previewUrl)
    }
    previewRefs.current = []
    setPreviewUrls([])
    setIdentityAnglePreviews([])
  }, [])

  const resetRunner = useCallback(() => {
    trendRunRequestRef.current = null
    setRetryingTrendFingerprint(null)
    setApprovedTrendQuote(null)
    setPhase('idle')
    setError(null)
    setHeightCm('')
    setWeightKg('')
    setPinterestModel('banana_pro')
    setUserValues(Object.fromEntries(userFields.map((field) => [field.key, ''])))
    setIdentityAngles([])
    setTrendPreviewFailed(false)
    clearPreviews()
    setUploadedReferences(exactSlots ? Array(exactReferenceCount).fill(null) : [])
    setPreviewUrls(exactSlots ? Array(exactReferenceCount).fill(null) : [])
    for (const input of inputRefs.current) {
      if (input) input.value = ''
    }
  }, [clearPreviews, exactReferenceCount, exactSlots, userFields])

  useEffect(() => {
    if (!open) {
      resetRunner()
      return
    }
    setUploadedReferences(exactSlots ? Array(exactReferenceCount).fill(null) : [])
    setPreviewUrls(exactSlots ? Array(exactReferenceCount).fill(null) : [])
    setIdentityAngles([])
    setIdentityAnglePreviews([])
    setUserValues(Object.fromEntries(userFields.map((field) => [field.key, ''])))
  }, [exactReferenceCount, exactSlots, open, resetRunner, trend?.id, userFields])

  useEffect(() => {
    setTrendPreviewFailed(false)
  }, [trend?.id])

  useEffect(() => clearPreviews, [clearPreviews])

  const validateImage = (file: File) => {
    const extension = file.name.split('.').pop()?.toLowerCase() || ''
    return file.type.startsWith('image/') || IMAGE_EXTENSIONS.has(extension)
  }

  const validateSlotFile = (slot: TrendReferenceSlot | undefined, file: File) => {
    if (!slot || slot.media_type === 'image') return validateImage(file)
    const extension = file.name.split('.').pop()?.toLowerCase() || ''
    if (slot.media_type === 'video') {
      return ['video/mp4', 'video/quicktime'].includes(file.type) || VIDEO_EXTENSIONS.has(extension)
    }
    return ['audio/mpeg', 'audio/wav'].includes(file.type) || AUDIO_EXTENSIONS.has(extension)
  }

  const removePrimaryReference = (slotIndex: number) => {
    if (busy) return
    const preview = previewUrls[slotIndex]
    if (preview?.startsWith('blob:')) URL.revokeObjectURL(preview)
    previewRefs.current = previewRefs.current.filter((url) => url !== preview)
    setPreviewUrls((current) => {
      const next = [...current]
      next[slotIndex] = null
      return next
    })
    setUploadedReferences((current) => {
      const next = [...current]
      next[slotIndex] = null
      return next
    })
    setError(null)
    setPhase('idle')
  }

  const uploadIntoSlot = async (slotIndex: number, file: File) => {
    if (!trend || busy) return
    const slot = referenceSlots[slotIndex]
    if (!validateSlotFile(slot, file)) {
      setPhase('error')
      setError(`Файл «${file.name}» не подходит для слота ${slot?.label || 'фото'}`)
      return
    }

    const localPreview = URL.createObjectURL(file)
    const previousPreview = previewUrls[slotIndex]
    if (previousPreview?.startsWith('blob:')) URL.revokeObjectURL(previousPreview)
    previewRefs.current = previewRefs.current.filter((url) => url !== previousPreview)
    previewRefs.current.push(localPreview)
    setPreviewUrls((current) => {
      const next = [...current]
      next[slotIndex] = localPreview
      return next
    })
    setError(null)
    setPhase('uploading')

    try {
      const uploaded = slot?.media_type === 'video'
        ? await uploadFile('video_reference', file)
        : slot?.media_type === 'audio'
          ? await uploadFile('audio_reference', file)
          : await uploadFile('image_reference', file)
      addSavedReference(uploaded)
      setUploadedReferences((current) => {
        const next = [...current]
        next[slotIndex] = uploaded
        return next
      })
      setPhase('idle')
    } catch (cause) {
      URL.revokeObjectURL(localPreview)
      previewRefs.current = previewRefs.current.filter((url) => url !== localPreview)
      setPreviewUrls((current) => {
        const next = [...current]
        next[slotIndex] = null
        return next
      })
      setUploadedReferences((current) => {
        const next = [...current]
        next[slotIndex] = null
        return next
      })
      setPhase('error')
      setError(cause instanceof Error ? cause.message : 'Не удалось загрузить фото')
    }
  }

  const handlePhotos = async (selectedFiles: File[]) => {
    if (!trend || busy || !selectedFiles.length) return
    if (completedReferences.length + selectedFiles.length > MAX_REFERENCES) {
      setPhase('error')
      setError(`Можно загрузить максимум ${MAX_REFERENCES} фото`)
      return
    }

    const invalidFile = selectedFiles.find((file) => !validateImage(file))
    if (invalidFile) {
      setPhase('error')
      setError(`Файл «${invalidFile.name}» не является изображением`)
      return
    }

    const localPreviews = selectedFiles.map((file) => URL.createObjectURL(file))
    previewRefs.current = [...previewRefs.current, ...localPreviews]
    setPreviewUrls((current) => [...current, ...localPreviews])
    setError(null)
    setPhase('uploading')

    try {
      const uploaded = await Promise.all(
        selectedFiles.map((file) => uploadFile('image_reference', file)),
      )
      for (const reference of uploaded) addSavedReference(reference)
      setUploadedReferences((current) => [...current, ...uploaded])
      setPhase('idle')
    } catch (cause) {
      for (const previewUrl of localPreviews) URL.revokeObjectURL(previewUrl)
      previewRefs.current = previewRefs.current.filter((url) => !localPreviews.includes(url))
      setPreviewUrls((current) => current.filter((url) => !url || !localPreviews.includes(url)))
      setPhase('error')
      setError(cause instanceof Error ? cause.message : 'Не удалось загрузить фото')
    }
  }

  const uploadPinterestAngles = async (selectedFiles: File[]) => {
    if (!trend || busy || !selectedFiles.length) return
    if (identityAngles.length + selectedFiles.length > maxPinterestAngles) {
      setPhase('error')
      setError(`Можно добавить максимум ${maxPinterestAngles} дополнительных ракурсов`)
      return
    }
    const invalidFile = selectedFiles.find((file) => !validateImage(file))
    if (invalidFile) {
      setPhase('error')
      setError(`Файл «${invalidFile.name}» не является изображением`)
      return
    }

    const localPreviews = selectedFiles.map((file) => URL.createObjectURL(file))
    previewRefs.current = [...previewRefs.current, ...localPreviews]
    setIdentityAnglePreviews((current) => [...current, ...localPreviews])
    setError(null)
    setPhase('uploading')

    try {
      const uploaded = await Promise.all(
        selectedFiles.map((file) => uploadFile('image_reference', file)),
      )
      for (const reference of uploaded) addSavedReference(reference)
      setIdentityAngles((current) => [...current, ...uploaded])
      setPhase('idle')
    } catch (cause) {
      for (const previewUrl of localPreviews) URL.revokeObjectURL(previewUrl)
      previewRefs.current = previewRefs.current.filter((url) => !localPreviews.includes(url))
      setIdentityAnglePreviews((current) => current.filter((url) => !localPreviews.includes(url)))
      setPhase('error')
      setError(cause instanceof Error ? cause.message : 'Не удалось загрузить дополнительные ракурсы')
    }
  }

  const removeIdentityAngle = (index: number) => {
    if (busy) return
    const preview = identityAnglePreviews[index]
    if (preview?.startsWith('blob:')) URL.revokeObjectURL(preview)
    previewRefs.current = previewRefs.current.filter((url) => url !== preview)
    setIdentityAnglePreviews((current) => current.filter((_, itemIndex) => itemIndex !== index))
    setIdentityAngles((current) => current.filter((_, itemIndex) => itemIndex !== index))
  }

  const selectPinterestModel = (model: PinterestModel) => {
    if (busy || model === pinterestModel) return
    const nextMaxAngles = model === 'seedream_5_pro' ? 3 : MAX_PINTEREST_ANGLES
    if (identityAngles.length > nextMaxAngles) {
      setPhase('error')
      setError(`Для Seedream 5 Pro оставьте не больше ${nextMaxAngles} дополнительных ракурсов`)
      return
    }
    setPinterestModel(model)
    setError(null)
    setPhase('idle')
  }

  const handleGenerate = async () => {
    if (!trend || busy || !readyToGenerate || insufficientTrendCredits) return
    setError(null)
    setPhase('generating')
    const referenceUrls = pinterestRepeat
      ? [
          uploadedReferences[0]?.url || '',
          uploadedReferences[1]?.url || '',
          ...identityAngles.map((reference) => reference.url),
        ].filter(Boolean)
      : completedReferences.map((reference) => reference.url)
    const referenceInputs: TrendReferenceInput[] = typedSlots
      ? referenceSlots.map((slot, index) => ({
          media_type: slot.media_type,
          position: slot.position,
          url: uploadedReferences[index]?.url || '',
        }))
      : []

    let clientRequestId: string | undefined
    if (!pinterestRepeat) {
      const fingerprint = trendRunFingerprint(trend.id, referenceUrls, userValues, modelEditVersion)
      if (trendRunRequestRef.current?.fingerprint !== fingerprint) {
        setRetryingTrendFingerprint(null)
        trendRunRequestRef.current = {
          fingerprint,
          id: createTrendRunRequestId(),
        }
      }
      clientRequestId = trendRunRequestRef.current.id
    }

    const runTrend = (
      trendId: number,
      refs: string[],
      values: Record<string, string>,
    ) => typedSlots
      ? runTrendApi(trendId, refs, values, clientRequestId, referenceInputs, confirmedTrendQuote?.quote_hash, ...(modelEditVersion === undefined ? [] : [modelEditVersion] as const))
      : runTrendApi(trendId, refs, values, clientRequestId, [], confirmedTrendQuote?.quote_hash, ...(modelEditVersion === undefined ? [] : [modelEditVersion] as const))

    try {
      if (!pinterestRepeat && isVideoTrend && !confirmedTrendQuote) {
        const quote = await quoteTrendVideo(trend.id, referenceUrls, userValues, referenceInputs, ...(modelEditVersion === undefined ? [] : [modelEditVersion] as const))
        setApprovedTrendQuote({
          fingerprint: trendRunFingerprint(trend.id, referenceUrls, userValues, modelEditVersion),
          quote,
        })
        setPhase('idle')
        return
      }
      const result = pinterestRepeat
        ? await runPinterestRepeatTrend(trend.id, referenceUrls, {
            heightCm: parseOptionalNumber(heightCm) as number,
            weightKg: parseOptionalNumber(weightKg) as number,
            model: pinterestModel,
          })
        : await runTrend(trend.id, referenceUrls, userValues)
      trendRunRequestRef.current = null
      setRetryingTrendFingerprint(null)
      setApprovedTrendQuote(null)
      addTask(result.task)
      setCredits(result.credits)
      if (result.detail) setTaskDetail(result.detail)
      selectTask(result.task)
      onOpenChange(false)
    } catch (cause) {
      setApprovedTrendQuote(null)
      if (
        !pinterestRepeat &&
        (!(cause instanceof TrendRunRequestError) || !cause.retrySameRequest)
      ) {
        trendRunRequestRef.current = null
        setRetryingTrendFingerprint(null)
      } else if (!pinterestRepeat && trendRunRequestRef.current && (!isVideoTrend || confirmedTrendQuote)) {
        // A previous launch may already have reserved credits. Reuse its request ID.
        setRetryingTrendFingerprint(trendRunRequestRef.current.fingerprint)
      }
      setPhase('error')
      setError(cause instanceof Error ? cause.message : 'Не удалось запустить тренд')
    }
  }

  const renderExactSlot = (label: string, index: number) => {
    const previewUrl = previewUrls[index]
    const uploaded = uploadedReferences[index]
    const slot = referenceSlots[index]
    const mediaType = slot?.media_type || 'image'
    const accept = mediaType === 'video'
      ? 'video/mp4,video/quicktime'
      : mediaType === 'audio'
        ? 'audio/mpeg,audio/wav'
        : 'image/jpeg,image/png,image/webp,image/heic,image/heif,image/avif'
    return (
      <div key={`${label}-${index}`} className="space-y-1.5">
        <div className="flex items-center gap-1.5 px-1">
          <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-muted-foreground">
            {label}
          </p>
          {pinterestRepeat ? (
            <span className="rounded-full bg-violet-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-violet-500">
              {index === 0 ? 'откуда' : 'кого вставляем'}
            </span>
          ) : null}
        </div>
        {slot?.image_choices?.length ? (
          <div className="grid grid-cols-2 gap-2">
            {slot.image_choices.map(option => (
              <button type="button" key={option.id} disabled={busy}
                aria-pressed={uploaded?.url === option.image_url}
                onClick={() => {
                  removePrimaryReference(index)
                  setUploadedReferences(current => {
                    const next = [...current]
                    next[index] = { id: option.id, name: option.label, url: option.image_url, type: 'image', size: 0 }
                    return next
                  })
                  setPreviewUrls(current => {
                    const next = [...current]
                    next[index] = normalizeMiniAppMediaUrl(option.image_url)
                    return next
                  })
                }}
                className={'rounded-xl border p-2 text-xs ' + (uploaded?.url === option.image_url ? 'border-gold' : 'border-border')}>
                <img src={normalizeMiniAppMediaUrl(option.image_url)} alt="" className="aspect-square w-full rounded-lg object-contain" />
                <span>{option.label}</span>
              </button>
            ))}
          </div>
        ) : null}
        {(!slot?.image_choices?.length || slot.allow_custom_image) ? <div className="relative">
          <label className="relative flex min-h-44 cursor-pointer flex-col overflow-hidden rounded-2xl border border-dashed border-border/70 bg-secondary/35 text-sm transition hover:border-gold/50">
            <input
              ref={(node) => { inputRefs.current[index] = node }}
              type="file"
              accept={accept}
              className="absolute inset-0 z-20 cursor-pointer opacity-0"
              disabled={busy}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0]
                event.currentTarget.value = ''
                if (file) void uploadIntoSlot(index, file)
              }}
            />
            {previewUrl && mediaType === 'video' ? (
              <video src={previewUrl} aria-label={label} className="h-36 w-full bg-black object-contain" controls playsInline />
            ) : previewUrl && mediaType === 'audio' ? (
              <div className="flex h-36 items-center px-3"><audio src={previewUrl} aria-label={label} className="w-full" controls /></div>
            ) : previewUrl ? (
              <img src={previewUrl} alt={label} className="h-36 w-full object-cover" />
            ) : (
              <div className="flex h-36 flex-col items-center justify-center gap-2 text-muted-foreground">
                {phase === 'uploading' ? (
                  <Loader2 className="h-7 w-7 animate-spin text-gold" />
                ) : (
                  mediaType === 'video' ? <Film className="h-7 w-7 text-gold" /> : <ImagePlus className="h-7 w-7 text-gold" />
                )}
                <span className="text-xs font-medium">Загрузить</span>
              </div>
            )}
            <div className="flex min-h-10 items-center justify-center px-2 py-2 text-center text-xs font-medium text-foreground">
              {uploaded ? 'Готово ✓' : mediaType === 'video' ? 'Ваше видео' : mediaType === 'audio' ? 'Ваше аудио' : index === 0 ? 'Ваше лицо' : 'Ваше фото'}
            </div>
          </label>
          {uploaded && !busy ? (
            <button
              type="button"
              aria-label={`Удалить ${label.toLowerCase()}`}
              onClick={() => removePrimaryReference(index)}
              className="absolute right-2 top-2 z-30 flex h-8 w-8 items-center justify-center rounded-full bg-background/90 text-foreground shadow"
            >
              <X className="h-4 w-4" />
            </button>
          ) : null}
        </div> : null}
      </div>
    )
  }

  if (trend && isHappyWanTrendItem(trend)) return (
    <Dialog open={open} modal={false} onOpenChange={next => { if (next || !isBalanceOpen) onOpenChange(next) }}>
      <DialogContent className="max-h-[92vh] max-w-lg overflow-y-auto border-border/60 bg-background p-4">
        <DialogTitle>{trend.title}</DialogTitle>
        {open ? <HappyWanForm key={trend.id} model={isHappyWanModel(trend.model) ? trend.model : undefined}
          trendId={trend.id} credits={state.user.credits} isAdmin={state.user.isAdmin}
          onQueued={result => {
            if (typeof result.credits === 'number') setCredits(result.credits)
            addTask({ task_id: result.internal_task_id, type: 'video', model: result.model || trend.model || 'happywan',
              model_label: result.model === 'happywan_prime' ? 'HappyWan Prime' : 'HappyWan',
              aspect_ratio: 'adaptive', prompt_preview: '', cost: result.reserve_cost,
              status: result.status === 'done' ? 'completed' : result.status === 'failed' ? 'failed' : 'pending',
              created_at: new Date().toISOString() })
          }} /> : null}
      </DialogContent>
    </Dialog>
  )

  if (trend && isWanTrendItem(trend)) return (
    <Dialog
      open={open}
      modal={false}
      onOpenChange={(nextOpen) => {
        // The checkout is outside this Radix dialog. Keep the current video
        // recipe and uploaded references when users tap a payment method.
        if (!nextOpen && isBalanceOpen) return
        onOpenChange(nextOpen)
      }}
    >
      <DialogContent className="max-h-[92vh] max-w-lg overflow-y-auto border-border/60 bg-background p-4">
        <DialogTitle>{trend.title}</DialogTitle>
        {open ? <Wan3PrimeForm model={trend.model === 'wan_3' || trend.model === 'wan_3_prime' ? trend.model : undefined} key={trend.id} trendId={trend.id} credits={state.user.credits} isAdmin={state.user.isAdmin}
          previewPriceHint={formatTrendRepeatPrice(trend)}
          onQueued={result => {
            if (typeof result.credits === 'number') setCredits(result.credits)
            addTask({ task_id: result.internal_task_id, type: 'video', model: result.model || (trend.model === 'wan_3' ? 'wan_3' : 'wan_3_prime'),
              model_label: result.model === 'wan_3' ? 'Wan 3.0 Video' : 'Wan 3.0 Video Prime', aspect_ratio: 'adaptive', prompt_preview: '', cost: result.reserve_cost,
              status: result.status === 'done' ? 'completed' : result.status === 'failed' ? 'failed' : 'pending', created_at: new Date().toISOString() })
          }} /> : null}
      </DialogContent>
    </Dialog>
  )

  return (
    <Dialog
      open={open}
      // A nested BalanceSheet must be keyboard/touch accessible without
      // unmounting this repeat editor and losing the uploaded references.
      modal={false}
      onOpenChange={(nextOpen) => {
        // Do not reset the trend on payment-layer outside interactions.
        if (!nextOpen && isBalanceOpen) return
        if (!busy) onOpenChange(nextOpen)
      }}
    >
      <DialogContent className="max-h-[92vh] max-w-lg overflow-y-auto border-border/60 bg-background p-4">
        <DialogTitle className="pr-8 font-serif text-lg">
          {pinterestRepeat ? 'Повтори фото с Pinterest' : trend?.title || 'Повторить тренд'}
        </DialogTitle>

        {trend?.generation_settings?.automatic_hidden_references ? (
          <div className="rounded-xl border border-gold/25 bg-gold/5 p-3 text-sm leading-relaxed text-muted-foreground">
            {typedSlots
              ? 'Замените выбранные автором фото, видео или аудио своими файлами. Остальные закреплённые референсы применятся автоматически и не показываются в приложении.'
              : 'Загрузите только своё лицо. Одежда, украшения, предметы и остальные закреплённые референсы применятся автоматически и не показываются в приложении.'}
          </div>
        ) : null}
        {trend?.generation_settings?.required_video_duration_seconds ? (
          <div className="rounded-xl border border-cyan/25 bg-cyan/5 p-3 text-sm text-muted-foreground">
            Видео для замены должно быть длительностью{' '}
            <strong className="text-foreground">
              {trend.generation_settings.required_video_duration_seconds} сек.
            </strong>{' '}
            — так цена останется той же, что указана на кнопке.
          </div>
        ) : null}

        {trend?.preview_url ? (
          isVideoTrend ? (
            <div
              style={{ aspectRatio: mediaAspectRatio(trend.generation_settings?.ratio) }}
              className="relative mx-auto max-h-[42vh] w-full max-w-full overflow-hidden rounded-2xl bg-black"
            >
              <video
                src={videoPreviewFrameUrl(trend.preview_url)}
                poster={trend.preview_poster_url ? normalizeMiniAppMediaUrl(trend.preview_poster_url) : undefined}
                loop
                controls
                data-audio-enabled="true"
                playsInline
                preload="metadata"
                onLoadedData={() => setTrendPreviewFailed(false)}
                onCanPlay={() => setTrendPreviewFailed(false)}
                onError={() => setTrendPreviewFailed(true)}
                className="h-full w-full object-contain"
              />
              {trendPreviewFailed && !trend.preview_poster_url ? (
                <div className="absolute inset-0 flex items-center justify-center bg-secondary/70 text-gold">
                  <Sparkles className="h-8 w-8" />
                </div>
              ) : null}
            </div>
          ) : pinterestRepeat ? null : (
            <img
              src={normalizeMiniAppMediaUrl(trend.preview_url)}
              alt={trend.title}
              className="max-h-[42vh] w-full rounded-2xl object-contain"
            />
          )
        ) : null}

        {pinterestRepeat ? (
          <>
            <div className="rounded-2xl border border-amber-300/30 bg-amber-200/10 p-3">
              <p className="text-xs font-semibold text-foreground">Как получить результат 1 в 1</p>
              <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                Слева — кадр, который повторяем. Справа — ваше основное фото. Генерация не запускается после загрузки: сначала добавьте все данные и нажмите «Создать».
              </p>
            </div>

            <div className="space-y-2">
              <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-muted-foreground">
                Модель
              </p>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={busy}
                  aria-pressed={pinterestModel === 'banana_pro'}
                  onClick={() => selectPinterestModel('banana_pro')}
                  className={`rounded-xl border px-3 py-2.5 text-xs font-semibold transition ${
                    pinterestModel === 'banana_pro'
                      ? 'border-gold/50 bg-gold/15 text-gold'
                      : 'border-border/60 bg-secondary/25 text-muted-foreground'
                  }`}
                >
                  Nano Banana Pro
                </button>
                <button
                  type="button"
                  disabled={busy}
                  aria-pressed={pinterestModel === 'seedream_5_pro'}
                  onClick={() => selectPinterestModel('seedream_5_pro')}
                  className={`rounded-xl border px-3 py-2.5 text-xs font-semibold transition ${
                    pinterestModel === 'seedream_5_pro'
                      ? 'border-gold/50 bg-gold/15 text-gold'
                      : 'border-border/60 bg-secondary/25 text-muted-foreground'
                  }`}
                >
                  Seedream 5 Pro
                </button>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              {referenceLabels.map(renderExactSlot)}
            </div>

            {uploadedReferences[0] ? (
              <div className="rounded-2xl border border-border/60 bg-secondary/20 p-3">
                <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-muted-foreground">Источник</p>
                <div className="mt-2 flex items-center gap-2">
                  <div className="flex h-8 w-8 items-center justify-center rounded-full bg-red-500/10 text-sm font-bold text-red-500">P</div>
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium text-foreground">
                      Референс с устройства
                    </p>
                    <p className="truncate text-[10px] text-muted-foreground">
                      {uploadedReferences[0]?.name || 'Референс загружен'}
                    </p>
                  </div>
                  <button
                    type="button"
                    aria-label="Удалить источник"
                    disabled={busy}
                    onClick={() => removePrimaryReference(0)}
                    className="flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground hover:bg-secondary"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>
            ) : null}

            {pinterestPrimaryReady ? (
              <>
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-3">
                    <p className="text-[10px] font-bold uppercase tracking-[0.15em] text-muted-foreground">
                      1–{maxPinterestAngles} ракурсов одного человека
                    </p>
                    <span className="text-[10px] text-muted-foreground">{identityAngles.length}/{maxPinterestAngles}</span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {identityAnglePreviews.map((preview, index) => (
                      <div key={`${preview}-${index}`} className="relative h-14 w-14 overflow-hidden rounded-xl border border-border/60">
                        <img src={preview} alt={`Дополнительный ракурс ${index + 1}`} className="h-full w-full object-cover" />
                        {!busy ? (
                          <button
                            type="button"
                            aria-label={`Удалить ракурс ${index + 1}`}
                            onClick={() => removeIdentityAngle(index)}
                            className="absolute right-0.5 top-0.5 flex h-5 w-5 items-center justify-center rounded-full bg-background/90 text-foreground"
                          >
                            <X className="h-3 w-3" />
                          </button>
                        ) : null}
                      </div>
                    ))}
                    {identityAngles.length < maxPinterestAngles ? (
                      <label className="relative flex h-14 w-14 cursor-pointer items-center justify-center rounded-xl border border-dashed border-border/70 bg-secondary/25 text-muted-foreground hover:border-gold/50 hover:text-foreground">
                        <input
                          ref={(node) => { inputRefs.current[2] = node }}
                          type="file"
                          multiple
                          accept="image/jpeg,image/png,image/webp,image/heic,image/heif,image/avif"
                          className="absolute inset-0 cursor-pointer opacity-0"
                          disabled={busy}
                          onChange={(event) => {
                            const files = Array.from(event.currentTarget.files || [])
                            event.currentTarget.value = ''
                            void uploadPinterestAngles(files)
                          }}
                        />
                        {phase === 'uploading' ? (
                          <Loader2 className="h-5 w-5 animate-spin" />
                        ) : (
                          <Plus className="h-5 w-5" />
                        )}
                      </label>
                    ) : null}
                  </div>
                  <p className="text-[10px] leading-relaxed text-muted-foreground">
                    Дополнительные ракурсы необязательны, но помогают точнее сохранить лицо, волосы и пропорции.
                  </p>
                </div>

                <div className="space-y-1 text-[11px] text-muted-foreground">
                  <p><span className="text-emerald-500">●</span> сцена, свет и поза считаются с референса</p>
                  <p><span className="text-emerald-500">●</span> лицо и внешность берутся только с твоего фото</p>
                </div>
              </>
            ) : null}

            <div className="grid grid-cols-2 gap-3">
              <label className="space-y-1.5">
                <span className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.15em] text-muted-foreground">
                  <Ruler className="h-3.5 w-3.5" /> Рост
                </span>
                <div className="relative">
                  <input
                    inputMode="numeric"
                    value={heightCm}
                    onChange={(event) => setHeightCm(event.target.value.replace(/[^0-9]/g, '').slice(0, 3))}
                    placeholder="165"
                    disabled={busy}
                    aria-invalid={Boolean(heightCm) && !validHeight}
                    className="h-11 w-full rounded-xl border border-border/70 bg-secondary/25 px-3 pr-9 text-base outline-none transition focus:border-gold/60"
                  />
                  <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-muted-foreground">см</span>
                </div>
              </label>
              <label className="space-y-1.5">
                <span className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.15em] text-muted-foreground">
                  <Weight className="h-3.5 w-3.5" /> Вес
                </span>
                <div className="relative">
                  <input
                    inputMode="numeric"
                    value={weightKg}
                    onChange={(event) => setWeightKg(event.target.value.replace(/[^0-9]/g, '').slice(0, 3))}
                    placeholder="55"
                    disabled={busy}
                    aria-invalid={Boolean(weightKg) && !validWeight}
                    className="h-11 w-full rounded-xl border border-border/70 bg-secondary/25 px-3 pr-9 text-base outline-none transition focus:border-gold/60"
                  />
                  <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-muted-foreground">кг</span>
                </div>
              </label>
            </div>
            <p className="-mt-1 text-[10px] leading-relaxed text-muted-foreground">
              Рост и вес обязательны, чтобы руки, шея и пропорции тела совпали с вами.
            </p>
            {heightCm && !validHeight ? (
              <p className="text-[10px] text-destructive">Рост должен быть от 120 до 230 см.</p>
            ) : null}
            {weightKg && !validWeight ? (
              <p className="text-[10px] text-destructive">Вес должен быть от 30 до 250 кг.</p>
            ) : null}
          </>
        ) : (
          <>
            <div className="rounded-2xl border border-gold/25 bg-gold/10 p-4 text-center">
              <Sparkles className="mx-auto h-6 w-6 text-gold" />
              <p className="mt-2 text-sm font-semibold text-foreground">
                {typedSlots ? 'Заполните заменяемые слоты' : exactSlots ? 'Добавьте фото по порядку' : 'Загрузите свои фото'}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                {exactSlots
                  ? 'Заполните все слоты. Генерация не начнётся сама — после загрузки нажмите «Сгенерировать».'
                  : 'Добавьте все нужные фото — можно по одному или несколькими заходами. Генерация начнётся только после нажатия кнопки «Сгенерировать».'}
              </p>
            </div>

            {exactSlots ? (
              <div className="grid grid-cols-2 gap-3">
                {referenceLabels.map(renderExactSlot)}
              </div>
            ) : (
              <>
                {previewUrls.length ? (
                  <div className="grid max-h-64 grid-cols-2 gap-2 overflow-y-auto rounded-2xl bg-secondary/20 p-2">
                    {previewUrls.filter(Boolean).map((previewUrl, index) => (
                      <img
                        key={`${previewUrl}-${index}`}
                        src={previewUrl || ''}
                        alt={`Референс ${index + 1}`}
                        className="h-28 w-full rounded-xl object-cover"
                      />
                    ))}
                  </div>
                ) : null}

                <label className="relative flex min-h-28 cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-border/70 bg-secondary/35 p-4 text-sm text-muted-foreground transition hover:border-gold/50 hover:text-foreground">
                  <input
                    ref={(node) => { inputRefs.current[0] = node }}
                    type="file"
                    multiple
                    accept="image/jpeg,image/png,image/webp,image/heic,image/heif,image/avif"
                    className="absolute inset-0 cursor-pointer opacity-0"
                    disabled={busy}
                    onChange={(event) => {
                      const files = Array.from(event.currentTarget.files || [])
                      event.currentTarget.value = ''
                      void handlePhotos(files)
                    }}
                  />
                  {busy ? (
                    <Loader2 className="h-7 w-7 animate-spin text-gold" />
                  ) : phase === 'error' ? (
                    <RefreshCcw className="h-7 w-7 text-gold" />
                  ) : (
                    <ImagePlus className="h-7 w-7 text-gold" />
                  )}
                  <span className="font-medium">
                    {phase === 'uploading'
                      ? 'Загружаю референсы…'
                      : phase === 'generating'
                        ? 'Запускаю тренд…'
                        : phase === 'error'
                          ? 'Добавить фото ещё раз'
                          : completedReferences.length
                            ? 'Добавить ещё фото'
                            : 'Выбрать фото'}
                  </span>
                  {!busy ? (
                    <span className="text-xs text-muted-foreground">
                      Выбрано {completedReferences.length} из {MAX_REFERENCES}
                    </span>
                  ) : null}
                </label>
              </>
            )}
          </>
        )}

        {!pinterestRepeat && userFields.length ? (
          <div className="space-y-3 rounded-2xl border border-border/60 bg-secondary/20 p-3">
            <div>
              <p className="text-sm font-semibold text-foreground">Персонализируйте шаблон</p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                Эти значения изменят только нужные детали. Скрытый prompt останется скрытым.
              </p>
            </div>
            {userFields.map((field) => {
              const value = userValues[field.key] || ''
              const valid = isTrendUserFieldValueValid(field, value)
              return (
                <label key={field.key} className="block space-y-1.5">
                  <span className="text-xs font-medium text-foreground">
                    {field.label}{field.required === false ? '' : ' *'}
                  </span>
                  <div className="relative">
                    <input
                      type={field.type === 'date' ? 'date' : 'text'}
                      inputMode={field.type === 'number' ? 'numeric' : 'text'}
                      value={value}
                      maxLength={field.type === 'date' ? undefined : Math.max(1, Math.min(160, field.max_length || 160))}
                      placeholder={field.placeholder || ''}
                      disabled={busy}
                      aria-invalid={Boolean(value) && !valid}
                      onChange={(event) => {
                        let nextValue = event.target.value
                        if (field.type === 'number') {
                          nextValue = nextValue.replace(/[^0-9.,-]/g, '').slice(0, 160)
                        }
                        setUserValues((current) => ({ ...current, [field.key]: nextValue }))
                        setError(null)
                      }}
                      className="h-11 w-full rounded-xl border border-border/70 bg-background/55 px-3 pr-12 text-sm text-foreground outline-none transition focus:border-gold/60"
                    />
                    {field.suffix ? (
                      <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-muted-foreground">
                        {field.suffix}
                      </span>
                    ) : null}
                  </div>
                  {value && !valid ? (
                    <p className="text-[10px] text-destructive">
                      {field.type === 'number'
                        ? 'Введите число'
                        : `Максимум ${Math.max(1, Math.min(160, field.max_length || 160))} символов`}
                    </p>
                  ) : null}
                </label>
              )
            })}
          </div>
        ) : null}

        {error ? (
          <p className="rounded-xl border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">
            {error}
          </p>
        ) : null}

        {isVideoTrend && confirmedTrendQuote && !pinterestRepeat ? (
          <p role="status" className="rounded-xl border border-gold/30 bg-gold/5 p-3 text-sm text-foreground">
            Видеореференсы: {confirmedTrendQuote.source_video_seconds} с + генерация: {confirmedTrendQuote.output_seconds} с.
            Итого {confirmedTrendQuote.billable_seconds} с; списание {confirmedTrendQuote.cost}🍌.
            {!confirmedTrendQuote.admin_free && !state.user.isAdmin ? ` На балансе: ${state.user.credits}🍌.` : null}
          </p>
        ) : null}
        {isVideoTrend && confirmedTrendQuote ? (
          <GenerationFundingOffer cost={confirmedTrendQuote.cost} credits={state.user.credits} adminFree={state.user.isAdmin} />
        ) : null}
        <Button
          type="button"
          disabled={busy || !readyToGenerate || insufficientTrendCredits}
          onClick={() => void handleGenerate()}
          className={pinterestRepeat ? 'h-12 text-base font-semibold' : undefined}
        >
          {phase === 'generating' ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : pinterestRepeat ? null : (
            <Sparkles className="h-4 w-4" />
          )}
          {phase === 'generating'
            ? 'Генерирую…'
            : pinterestRepeat
              ? 'Создать →'
              : isVideoTrend
                ? confirmedTrendQuote
                  ? 'Подтвердить ' + confirmedTrendQuote.cost + '🍌 и запустить'
                  : 'Рассчитать точную стоимость'
                : repeatCost
                  ? 'Сгенерировать · ' + repeatCost + '🍌'
                  : 'Сгенерировать'}
        </Button>

        {pinterestRepeat && !readyToGenerate ? (
          <p className="text-center text-[10px] text-muted-foreground">
            Для запуска нужны референс, ваше фото, рост и вес. Загрузка фото сама генерацию не запускает.
          </p>
        ) : null}

        {!pinterestRepeat ? (
          <Button
            type="button"
            variant="secondary"
            disabled={busy}
            onClick={() => onOpenChange(false)}
          >
            Закрыть
          </Button>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
